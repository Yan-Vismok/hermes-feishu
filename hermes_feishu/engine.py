"""Bridge engine.

Wires a :class:`~hermes_feishu.channel.base.Channel` (Feishu) to a
:class:`~hermes_feishu.backend.base.Backend` (Multica) and drives the
per-session message loop:

    inbound Feishu message
      -> router resolves the target Multica agent
      -> state reserves the Feishu message id (one issue per message)
      -> backend creates an issue (triggers the agent)
      -> a poll coroutine awaits the agent's reply
      -> the reply is sent back to the Feishu chat (with retry on send failure)

Everything is transport-agnostic: the engine talks only to the Channel and
Backend interfaces.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from .backend.base import Backend
from .channel.base import CardAction, Channel
from .config import Settings
from .router import Router
from .state import BridgeState

logger = logging.getLogger(__name__)


def _utcnow_iso() -> str:
    """Current UTC time as an RFC3339 string (seconds precision).

    Only used as a fallback when a backend cannot supply a server-side
    timestamp; the engine prefers server time for cursors to avoid clock skew
    and seconds-precision reply loss (defect 1).
    """
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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
        send_retries: int = 3,
        send_backoff: float = 0.5,
    ) -> None:
        self.settings = settings
        self.channel = channel
        self.backend = backend
        self.router = router or Router()
        self.state = state or BridgeState(settings.state_path)
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        self.send_retries = send_retries
        self.send_backoff = send_backoff
        self._tasks: set[asyncio.Task] = set()
        self._stop = asyncio.Event()

    async def start(self) -> None:
        """Register the inbound handler, start the channel, and run until stopped."""
        await self.channel.on_message(self._on_message)
        await self.channel.on_card_action(self._on_card_action)
        logger.info("Engine.start() with %d agent route(s).", len(self.router.routes()))
        await self.channel.start()
        await self._stop.wait()

    async def _on_card_action(self, event: CardAction) -> None:
        """Append a confirm/reject result once for each callback event."""
        if not self.state.reserve_callback(event.event_id):
            logger.info("Engine: duplicate card callback=%s; skipping", event.event_id)
            return
        label = "confirmed" if event.action == "confirm" else "rejected"
        content = f"Feishu user {label} this request."
        if event.correlation_id:
            content += f" Correlation: `{event.correlation_id}`."
        try:
            await self.backend.append_comment(event.issue_id, content)
        except Exception:
            self.state.release_callback(event.event_id)
            logger.exception("Engine: failed to append card callback for issue=%s", event.issue_id)
            raise
        self.state.commit_callback(event.event_id, event.issue_id)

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

        # Reserve the msg_id BEFORE yielding to the trigger subprocess. A Feishu
        # WebSocket re-delivery of the same msg_id while the first trigger is
        # still running would otherwise pass the dedup check (TOCTOU, defect 3)
        # and create a second issue. Released on failure so a retry can re-trigger.
        if self.state.has_msg(msg_id):
            logger.info("Engine: duplicate msg=%s already routed; skipping", msg_id)
            return
        if not self.state.reserve_msg(msg_id):
            logger.info("Engine: duplicate msg=%s already in flight; skipping", msg_id)
            return

        agent_id = route.multica_agent_id
        logger.info("Engine: inbound msg=%s sender=%s -> agent=%s", msg_id, sender_id, agent_id)

        try:
            result = await self.backend.trigger_agent(agent_id, text)
        except Exception:
            logger.exception("Engine: trigger_agent failed for msg=%s", msg_id)
            self.state.release_msg(msg_id)
            await self._safe_send(chat_id, "触发 agent 失败，请稍后重试。")
            return

        if not result.issue_id:
            logger.error("Engine: trigger_agent returned empty issue id for msg=%s", msg_id)
            self.state.release_msg(msg_id)
            await self._safe_send(chat_id, "触发 agent 失败：未创建任务。")
            return

        self.state.commit_msg(msg_id, result.issue_id)
        # Seed the poll cursor with the issue's server-side creation time, not
        # local now. The agent's reply is server-timestamped strictly after the
        # issue exists, so the strict ``<=`` dedup filter never skips it - this
        # is what eliminates the clock-skew / seconds-precision reply loss
        # (defect 1).
        self.state.set_cursor(result.issue_id, result.created_at or _utcnow_iso())

        task = asyncio.create_task(self._poll_and_reply(result.issue_id, chat_id, msg_id))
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

        M1 delivers one reply per inbound message; the coroutine exits after
        forwarding the first reply (or after ``poll_timeout`` seconds). If
        delivery keeps failing the cursor is NOT advanced, so the same reply is
        re-fetched and retried across poll cycles until success or timeout
        (defect 2: never consume a reply we could not deliver).
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.poll_timeout
        saw_reply = False
        while not self._stop.is_set() and loop.time() < deadline:
            since = self.state.get_cursor(issue_id) or _utcnow_iso()
            try:
                reply = await self.backend.await_reply(issue_id, since)
            except Exception:
                logger.exception("Engine: await_reply failed for issue=%s", issue_id)
                reply = None

            if reply:
                saw_reply = True
                logger.info("Engine: reply for issue=%s -> chat=%s", issue_id, chat_id)
                delivered = await self._deliver_reply(chat_id, reply.content)
                if delivered:
                    # Advance the cursor to the reply's server-side created_at
                    # so the next poll does not re-deliver it (defect 1).
                    self.state.set_cursor(issue_id, reply.created_at or _utcnow_iso())
                    return
                # Delivery failed after retries: keep the cursor (reply not
                # consumed) and fall through to sleep + retry on the next cycle.

            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval)
            except TimeoutError:
                continue
            else:
                return  # stop signaled

        if saw_reply:
            logger.error(
                "Engine: poll timeout for issue=%s msg=%s: reply seen but undeliverable",
                issue_id,
                msg_id,
            )
        else:
            logger.warning("Engine: poll timeout (no reply) for issue=%s msg=%s", issue_id, msg_id)

    async def _deliver_reply(self, chat_id: str, text: str) -> bool:
        """Deliver a reply with limited retries + linear backoff.

        Returns True on success. On failure (all attempts exhausted) returns
        False and logs an alert; the caller must NOT advance the poll cursor so
        the reply is re-fetched and retried on the next poll cycle (defect 2).
        """
        for attempt in range(1, self.send_retries + 1):
            if self._stop.is_set():
                return False
            try:
                await self.channel.send_reply(chat_id, text)
                return True
            except Exception:
                logger.warning(
                    "Engine: send_reply attempt %d/%d failed for chat=%s",
                    attempt,
                    self.send_retries,
                    chat_id,
                    exc_info=True,
                )
                if attempt < self.send_retries:
                    await asyncio.sleep(self.send_backoff * attempt)
        logger.error(
            "Engine: reply delivery failed after %d attempts for chat=%s; "
            "cursor not advanced, will retry on next poll",
            self.send_retries,
            chat_id,
        )
        return False

    async def _safe_send(self, chat_id: str, text: str) -> None:
        """Best-effort send for error notices; never propagates to the caller."""
        try:
            await self.channel.send_reply(chat_id, text)
        except Exception:
            logger.exception("Engine: send_reply failed for chat=%s", chat_id)
