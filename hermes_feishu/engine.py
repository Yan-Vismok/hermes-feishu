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
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from .backend.base import Backend
from .channel.base import Channel
from .config import Settings
from .router import Router
from .state import BridgeState

logger = logging.getLogger(__name__)


def _utcnow_iso() -> str:
    """Current UTC time as an RFC3339 string (seconds precision)."""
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
    ) -> None:
        self.settings = settings
        self.channel = channel
        self.backend = backend
        self.router = router or Router()
        self.state = state or BridgeState(settings.state_path)
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        self._tasks: set[asyncio.Task] = set()
        self._stop = asyncio.Event()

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

    async def _on_message(
        self, chat_id: str, msg_id: str, text: str, sender_id: str
    ) -> None:
        """Handle one inbound Feishu message end to end (trigger + poll)."""
        route = self._resolve_route()
        if route is None:
            logger.warning("Engine: no route for chat=%s; dropping message", chat_id)
            await self._safe_send(chat_id, "未配置处理该消息的 agent。")
            return

        if self.state.has_msg(msg_id):
            logger.info("Engine: duplicate msg=%s already routed; skipping", msg_id)
            return

        agent_id = route.multica_agent_id
        logger.info("Engine: inbound msg=%s sender=%s -> agent=%s", msg_id, sender_id, agent_id)

        try:
            issue_id = await self.backend.trigger_agent(agent_id, text)
        except Exception:
            logger.exception("Engine: trigger_agent failed for msg=%s", msg_id)
            await self._safe_send(chat_id, "触发 agent 失败，请稍后重试。")
            return

        if not issue_id:
            logger.error("Engine: trigger_agent returned empty issue id for msg=%s", msg_id)
            await self._safe_send(chat_id, "触发 agent 失败：未创建任务。")
            return

        self.state.set_msg(msg_id, issue_id)
        self.state.set_cursor(issue_id, _utcnow_iso())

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

        M1 delivers one reply per inbound message; the coroutine exits after
        forwarding the first reply (or after ``poll_timeout`` seconds).
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.poll_timeout
        while not self._stop.is_set() and loop.time() < deadline:
            since = self.state.get_cursor(issue_id) or _utcnow_iso()
            try:
                reply = await self.backend.await_reply(issue_id, since)
            except Exception:
                logger.exception("Engine: await_reply failed for issue=%s", issue_id)
                reply = None

            if reply:
                logger.info("Engine: reply for issue=%s -> chat=%s", issue_id, chat_id)
                await self._safe_send(chat_id, reply)
                self.state.set_cursor(issue_id, _utcnow_iso())
                return

            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval)
            except TimeoutError:
                continue
            else:
                return  # stop signaled

        logger.warning("Engine: poll timeout (no reply) for issue=%s msg=%s", issue_id, msg_id)

    async def _safe_send(self, chat_id: str, text: str) -> None:
        """Best-effort send_reply that never propagates to the caller."""
        try:
            await self.channel.send_reply(chat_id, text)
        except Exception:
            logger.exception("Engine: send_reply failed for chat=%s", chat_id)
