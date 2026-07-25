"""Bridge engine.

Wires a :class:`~hermes_feishu.channel.base.Channel` (Feishu) to a
:class:`~hermes_feishu.backend.base.Backend` (Multica) and drives the
per-session message loop:

    inbound Feishu message
      -> router resolves the target Multica agent
      -> state dedups by Feishu message id (one issue per message)
      -> backend creates an issue (triggers the agent)
      -> a poll coroutine awaits the agent's reply
      -> the reply is sent back to the Feishu chat

Everything is transport-agnostic: the engine talks only to the Channel and
Backend interfaces.

Reliability notes (hardened in KAP-19):

* **Dedup by comment id, not timestamp.** The poll cursor is the id of the
  last delivered agent comment. A timestamp cursor was fragile under
  same-second replies and local/server clock skew (it silently dropped the
  agent's reply). The first poll fetches every comment on the freshly-created
  issue (there are no prior agent replies to re-deliver), so skew is moot.
* **Send-retry-confirm-advance.** A reply is marked delivered only after the
  outbound send succeeds (with bounded retries). On persistent send failure
  the cursor is left untouched so the next poll re-fetches the same reply and
  tries again - a send failure never permanently loses a reply.
* **Reserve before trigger.** A Feishu message id is reserved in an in-memory
  in-flight set *before* the async ``trigger_agent`` call, closing the
  check-then-set TOCTOU window under WS redelivery.
"""

from __future__ import annotations

import asyncio
import logging

from .backend.base import Backend
from .channel.base import Channel
from .config import Settings
from .router import Router
from .state import BridgeState

logger = logging.getLogger(__name__)


class Engine:
    """Core message-processing engine."""

    def __init__(
        self,
        settings: Settings,
        channel: Channel,
        backend: Backend,
        router: Router | None = None,
        state: BridgeState | None = None,
        *,
        poll_interval: float = 5.0,
        poll_timeout: float = 600.0,
        send_attempts: int = 3,
        send_retry_backoff: float = 0.5,
    ) -> None:
        self.settings = settings
        self.channel = channel
        self.backend = backend
        self.router = router or Router()
        self.state = state or BridgeState(settings.state_path)
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        self.send_attempts = send_attempts
        self.send_retry_backoff = send_retry_backoff
        self._tasks: set[asyncio.Task] = set()
        self._stop = asyncio.Event()
        # msg_ids whose trigger is in flight (in-memory; closes the TOCTOU
        # window between the dedup check and set_msg). Single-process for M1.
        self._in_flight: set[str] = set()

    async def start(self) -> None:
        """Register the inbound handler, start the channel, and run until stopped."""
        await self.channel.on_message(self._on_message)
        logger.info("Engine.start() with %d agent route(s).", len(self.router.routes()))
        await self.channel.start()
        await self._stop.wait()

    async def stop(self) -> None:
        """Signal the engine and channel to shut down."""
        self._stop.set()
        for task in list(self._tasks):
            task.cancel()
        await self.channel.stop()

    async def _on_message(self, chat_id: str, msg_id: str, text: str, sender_id: str) -> None:
        """Handle one inbound Feishu message end to end (trigger + poll)."""
        route = self._resolve_route()
        if route is None:
            logger.warning("Engine: no route for chat=%s; dropping message", chat_id)
            await self._safe_send(chat_id, "未配置处理该消息的 agent。")
            return

        # Reserve *before* the async trigger so a WS redelivery of the same
        # msg_id landing while trigger_agent is awaited cannot pass the dedup
        # check and create a second issue (TOCTOU). ``has_msg`` covers the
        # persisted (restart) case; ``_in_flight`` covers the in-process case.
        if self.state.has_msg(msg_id) or msg_id in self._in_flight:
            logger.info("Engine: duplicate/in-flight msg=%s already routed; skipping", msg_id)
            return

        agent_id = route.multica_agent_id
        logger.info("Engine: inbound msg=%s sender=%s -> agent=%s", msg_id, sender_id, agent_id)

        self._in_flight.add(msg_id)
        try:
            issue_id = await self.backend.trigger_agent(agent_id, text)
        except Exception:
            logger.exception("Engine: trigger_agent failed for msg=%s", msg_id)
            self._in_flight.discard(msg_id)
            await self._safe_send(chat_id, "触发 agent 失败，请稍后重试。")
            return

        if not issue_id:
            logger.error("Engine: trigger_agent returned empty issue id for msg=%s", msg_id)
            self._in_flight.discard(msg_id)
            await self._safe_send(chat_id, "触发 agent 失败：未创建任务。")
            return

        self.state.set_msg(msg_id, issue_id)
        self._in_flight.discard(msg_id)

        task = asyncio.create_task(self._poll_and_reply(issue_id, chat_id, msg_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _resolve_route(self):
        """Pick the agent route for the current channel.

        Uses the channel's own Feishu app id when available (multi-app ready);
        falls back to the single configured route for the M1 single-link case.
        """
        app_id = getattr(self.channel, "app_id", None)
        route = self.router.resolve(app_id) if app_id else None
        if route is None:
            routes = self.router.routes()
            if len(routes) == 1:
                route = routes[0]
        return route

    async def _poll_and_reply(self, issue_id: str, chat_id: str, msg_id: str) -> None:
        """Poll the backend for an agent reply and forward it to Feishu.

        M1 delivers one reply per inbound message. The loop exits after
        forwarding the first successfully-sent reply (or after
        ``poll_timeout`` seconds). A reply whose send keeps failing is not
        marked delivered, so the loop re-fetches and retries it each round
        until it either goes out or the poll timeout elapses.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.poll_timeout
        while not self._stop.is_set() and loop.time() < deadline:
            skip_comment_id = self.state.get_delivered(issue_id)
            try:
                reply = await self.backend.await_reply(
                    issue_id, since=None, skip_comment_id=skip_comment_id
                )
            except Exception:
                logger.exception("Engine: await_reply failed for issue=%s", issue_id)
                reply = None

            if reply is not None:
                delivered = await self._deliver_reply(chat_id, reply.content)
                if delivered:
                    self.state.set_delivered(issue_id, reply.comment_id or "")
                    logger.info(
                        "Engine: reply for issue=%s delivered -> chat=%s", issue_id, chat_id
                    )
                    return
                # Send failed after retries: leave the cursor untouched so the
                # next round re-fetches the same reply and tries again.
                logger.error(
                    "Engine: reply delivery failed for issue=%s msg=%s; will retry",
                    issue_id,
                    msg_id,
                )

            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval)
            except TimeoutError:
                continue
            else:
                return  # stop signaled

        logger.warning("Engine: poll timeout (no reply) for issue=%s msg=%s", issue_id, msg_id)

    async def _deliver_reply(self, chat_id: str, text: str) -> bool:
        """Send a reply with bounded retries; return True on success.

        A transient Feishu API failure is retried a few times with backoff.
        Persistent failure returns False so the caller leaves the dedup cursor
        untouched and re-fetches the reply on the next poll round.
        """
        for attempt in range(self.send_attempts):
            try:
                await self.channel.send_reply(chat_id, text)
                return True
            except Exception:
                logger.warning(
                    "Engine: send_reply attempt %d/%d failed for chat=%s",
                    attempt + 1,
                    self.send_attempts,
                    chat_id,
                    exc_info=True,
                )
                if attempt < self.send_attempts - 1 and self.send_retry_backoff > 0:
                    await asyncio.sleep(self.send_retry_backoff)
        return False

    async def _safe_send(self, chat_id: str, text: str) -> None:
        """Best-effort send_reply for non-critical notices; never propagates.

        Used for user-facing error notices (e.g. "触发 agent 失败") where a
        delivery failure should not disrupt the engine. Reply delivery uses
        :meth:`_deliver_reply` instead, which retries and reports failure.
        """
        try:
            await self.channel.send_reply(chat_id, text)
        except Exception:
            logger.exception("Engine: send_reply failed for chat=%s", chat_id)
