"""Bridge engine.

Wires an inbound channel (Feishu) to an agent backend (Multica) and drives the
message loop:

  inbound message
    -> router resolves the agent for the channel's Feishu app (+ whitelist)
    -> state dedups by feishu msg_id (an issue is created only once)
    -> backend.trigger_agent creates the Multica issue
    -> a per-issue polling coroutine awaits the agent reply
    -> channel.send_reply delivers it back to the Feishu chat

One polling coroutine is spawned per issue (``每会话一协程``); the asyncio event
loop multiplexes them. A duplicate inbound message never creates a second issue
and never re-sends a reply that was already delivered.
"""

from __future__ import annotations

import asyncio
import logging

from .backend.base import Backend
from .channel.base import Channel
from .config import Settings
from .router import Router
from .state import StateStore

logger = logging.getLogger(__name__)


class Engine:
    """Core message-processing engine."""

    def __init__(
        self,
        settings: Settings,
        channel: Channel,
        backend: Backend,
        router: Router | None = None,
        state: StateStore | None = None,
        *,
        feishu_app_id: str | None = None,
        poll_interval: float = 5.0,
    ) -> None:
        self.settings = settings
        self.channel = channel
        self.backend = backend
        self.router = router or Router()
        self.state = state or StateStore(settings.state_dir)
        # The Feishu app id this engine's channel represents. When unset, the
        # engine falls back to the single configured route (M1 single-link).
        self._bound_app_id = feishu_app_id or settings.feishu_app_id
        self._poll_interval = poll_interval
        self._tasks: set[asyncio.Task] = set()
        self._active_polls: dict[str, asyncio.Task] = {}
        self._stopping = False

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    async def start(self) -> None:
        """Register the inbound handler and start the channel."""
        await self.channel.on_message(self._on_message)
        logger.info(
            "Engine.start(): %d route(s), bound app=%s",
            len(self.router.routes()),
            self._bound_app_id or "(single-route fallback)",
        )
        await self.channel.start()

    async def stop(self) -> None:
        """Cancel pollers and stop the channel."""
        self._stopping = True
        for task in list(self._tasks):
            task.cancel()
        await self.channel.stop()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        logger.info("Engine.stop()")

    # ------------------------------------------------------------------ #
    # Routing
    # ------------------------------------------------------------------ #

    def _resolve_route(self, user_id: str | None):
        app_id = self._bound_app_id
        if app_id:
            return self.router.resolve_agent(app_id, user_id)
        routes = self.router.routes()
        if len(routes) == 1:
            # M1 single-link: use the only route, still honoring its whitelist.
            return self.router.resolve_agent(routes[0].feishu_app_id, user_id)
        return None

    # ------------------------------------------------------------------ #
    # Inbound handling
    # ------------------------------------------------------------------ #

    async def _on_message(
        self, chat_id: str, msg_id: str, text: str, sender_id: str
    ) -> None:
        if not text or not text.strip():
            logger.debug("Engine: empty message %s, ignoring", msg_id)
            return

        route = self._resolve_route(sender_id)
        if route is None:
            logger.warning(
                "Engine: no route for app=%s sender=%s (msg=%s)",
                self._bound_app_id or "(single)",
                sender_id,
                msg_id,
            )
            await self.channel.send_reply(chat_id, "未配置处理该消息的 agent。")
            return

        issue_id = await self.state.get_issue_id(msg_id)
        if issue_id is None:
            try:
                issue_id = await self.backend.trigger_agent(route.multica_agent_id, text)
            except Exception as exc:
                logger.exception("Engine: trigger_agent failed for msg=%s", msg_id)
                await self.channel.send_reply(chat_id, f"触发 agent 失败：{exc}")
                return
            await self.state.remember_issue(msg_id, issue_id)
            logger.info(
                "Engine: msg=%s -> issue=%s (agent=%s)",
                msg_id,
                issue_id,
                route.multica_agent_id,
            )
        else:
            logger.info("Engine: duplicate msg=%s, existing issue=%s", msg_id, issue_id)

        if await self.state.is_replied(msg_id):
            logger.info("Engine: msg=%s already replied, not re-polling", msg_id)
            return

        if issue_id in self._active_polls:
            logger.info("Engine: issue=%s already being polled, not respawning", issue_id)
            return

        task = asyncio.create_task(self._poll_and_reply(chat_id, msg_id, issue_id))
        self._tasks.add(task)
        self._active_polls[issue_id] = task
        task.add_done_callback(self._on_poll_done)

    def _on_poll_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        # Drop this issue from the active set only if it is still our task.
        for issue_id, active in list(self._active_polls.items()):
            if active is task:
                self._active_polls.pop(issue_id, None)
                break

    # ------------------------------------------------------------------ #
    # Polling
    # ------------------------------------------------------------------ #

    async def _poll_and_reply(self, chat_id: str, msg_id: str, issue_id: str) -> None:
        try:
            while not self._stopping:
                cursor = await self.state.get_cursor(issue_id)
                try:
                    reply = await self.backend.await_reply(issue_id, cursor)
                except Exception:
                    logger.exception(
                        "Engine: await_reply failed for issue=%s; retrying", issue_id
                    )
                    await asyncio.sleep(self._poll_interval)
                    continue

                # Mirror the backend's advanced cursor into durable state.
                backend_cursor = self.backend.get_cursor(issue_id)
                if backend_cursor:
                    await self.state.set_cursor(issue_id, backend_cursor)

                if reply is not None:
                    await self.channel.send_reply(chat_id, reply)
                    await self.state.mark_replied(msg_id)
                    logger.info(
                        "Engine: delivered reply for msg=%s issue=%s", msg_id, issue_id
                    )
                    return

                await asyncio.sleep(self._poll_interval)
        except asyncio.CancelledError:
            logger.debug("Engine: poll cancelled for issue=%s", issue_id)
            raise
