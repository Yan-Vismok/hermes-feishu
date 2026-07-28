"""Feishu (Lark) channel adapter.

Implements the :class:`Channel` contract on top of the Feishu SDK
(``lark-oapi``):

* **Inbound:** a WebSocket long-connection client (``lark.ws.Client``) subscribes
  to ``im.message.receive_v1`` events. No public ingress / callback URL is
  required - the SDK holds the connection open and auto-reconnects.
* **Outbound:** :meth:`FeishuChannel.send_reply` posts a text message or an
  interactive card through the ``im/v1/messages`` API.

Credentials (``FEISHU_APP_ID`` / ``FEISHU_APP_SECRET``) are injected via the
constructor (sourced from :class:`~hermes_feishu.config.Settings`); they are
never hardcoded or committed.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import threading
from collections.abc import Awaitable
from typing import Any

import lark_oapi as lark
import lark_oapi.ws.client as _lark_ws_client
from lark_oapi.api.im.v1 import (
    CreateMessageRequest,
    CreateMessageRequestBody,
    P2ImMessageReceiveV1,
)
from lark_oapi.event.callback.model.p2_card_action_trigger import (
    P2CardActionTrigger,
    P2CardActionTriggerResponse,
)

from .base import (
    CardAction,
    CardActionHandler,
    Channel,
    ChannelError,
    ChatMessage,
    Mention,
    MessageHandler,
)

logger = logging.getLogger(__name__)


# --- lark-oapi event-loop shim ------------------------------------------- #
#
# lark-oapi's WebSocket client captures a single event loop at import time
# (``lark_oapi.ws.client.loop``) and every ``lark.ws.Client`` shares it. That
# breaks this bridge in two ways:
#
#   1. ``feishu.py`` is imported lazily *while* the bridge's ``asyncio.run()``
#      loop is already running, so the captured loop is the running main loop.
#      ``ws.Client.start()`` then calls ``loop.run_until_complete(...)`` on a
#      loop that is already running -> ``RuntimeError: This event loop is
#      already running`` (every channel crashed on startup).
#   2. The captured loop is a singleton, so N concurrent channels cannot share
#      it (``run_until_complete`` is not reentrant) - one would run, the rest
#      would crash with the same error.
#
# The shim replaces that module-global ``loop`` with a per-thread proxy: each
# FeishuChannel runs its WS client on a dedicated daemon thread with its own
# event loop, and lark's internal ``loop.run_until_complete`` / ``loop.create_task``
# calls are routed to the calling thread's loop. Those are the only loop methods
# lark's ws client uses, so a small proxy suffices.


class _ThreadLocalLoopProxy:
    """Routes lark's module-global ``loop`` to a per-thread event loop.

    ``bind()`` is called on each WS thread before ``ws.Client.start()``; lark's
    internal references to the global ``loop`` then resolve to that thread's
    loop through this proxy.
    """

    def __init__(self) -> None:
        self._local = threading.local()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._local.loop = loop

    @property
    def _loop(self) -> asyncio.AbstractEventLoop:
        loop = getattr(self._local, "loop", None)
        if loop is None:
            raise RuntimeError(
                "no event loop bound to this thread; call bind() on the WS thread first"
            )
        return loop

    def run_until_complete(self, coro: Awaitable[Any]) -> Any:
        return self._loop.run_until_complete(coro)  # type: ignore[arg-type]

    def create_task(self, coro: Awaitable[Any]) -> asyncio.Task[Any]:
        return self._loop.create_task(coro)  # type: ignore[arg-type]


# Replace lark's import-time-captured global loop with the per-thread proxy.
# Done once at import; the proxy is only ever touched on WS threads (in start()
# and the coroutines lark schedules there), so the main thread never hits it.
_lark_ws_client.loop = _ThreadLocalLoopProxy()


class FeishuChannel(Channel):
    """Feishu bot channel adapter (lark-oapi WebSocket + im/v1)."""

    name = "feishu"

    def __init__(
        self,
        app_id: str,
        app_secret: str,
        *,
        receive_id_type: str = "chat_id",
        client: Any | None = None,
        ws_client: Any | None = None,
        log_level: int = lark.LogLevel.INFO,
    ) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        # Outbound target type: "chat_id" (default; works for p2p and group) or
        # "open_id". Inbound events always carry a chat_id, so replying to the
        # chat is the natural default.
        self.receive_id_type = receive_id_type
        # Injectable for tests; built lazily in start() from the credentials.
        self._client = client
        self._ws_client = ws_client
        self._log_level = log_level
        self._handler: MessageHandler | None = None
        self._card_action_handler: CardActionHandler | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._ws_thread: threading.Thread | None = None

    # ------------------------------------------------------------------ #
    # Inbound
    # ------------------------------------------------------------------ #

    async def on_message(self, handler: MessageHandler) -> None:
        """Register the inbound-message callback."""
        self._handler = handler

    async def on_card_action(self, handler: CardActionHandler) -> None:
        self._card_action_handler = handler

    @staticmethod
    def parse_card_action(event: P2CardActionTrigger) -> CardAction | None:
        """Convert lark's callback payload to the channel-neutral contract."""
        data = getattr(event, "event", None)
        action = getattr(data, "action", None)
        value = getattr(action, "value", None)
        if not isinstance(value, dict):
            return None
        action_name = value.get("action")
        issue_id = value.get("issue_id")
        if action_name not in {"confirm", "reject"} or not issue_id:
            return None
        context = getattr(data, "context", None)
        operator = getattr(data, "operator", None)
        correlation_id = str(value.get("correlation_id") or value.get("msg_id") or "")
        operator_id = getattr(operator, "open_id", None) or getattr(operator, "user_id", None) or ""
        header = getattr(event, "header", None)
        event_id = str(getattr(header, "event_id", None) or getattr(event, "event_id", None) or "")
        if not event_id:
            event_id = ":".join((str(issue_id), correlation_id, str(operator_id), str(action_name)))
        return CardAction(
            action=str(action_name),
            issue_id=str(issue_id),
            chat_id=str(value.get("chat_id") or getattr(context, "open_chat_id", None) or ""),
            msg_id=str(value.get("msg_id") or getattr(context, "open_message_id", None) or ""),
            correlation_id=correlation_id,
            event_id=event_id,
            operator_id=str(operator_id),
        )

    def _on_card_action(self, event: P2CardActionTrigger) -> P2CardActionTriggerResponse:
        parsed = self.parse_card_action(event)
        if parsed is None or self._card_action_handler is None:
            logger.warning("FeishuChannel: dropped invalid or unhandled card callback")
            return P2CardActionTriggerResponse()
        try:
            result = self._card_action_handler(parsed)
        except Exception:
            logger.exception("FeishuChannel: card action handler raised")
        else:
            if inspect.isawaitable(result):
                self._schedule_async(result)
        return P2CardActionTriggerResponse(
            {"toast": {"type": "success", "content": "Action received"}}
        )

    @staticmethod
    def parse_event(event: P2ImMessageReceiveV1) -> tuple[str, str, str, str] | None:
        """Extract ``(chat_id, msg_id, text, sender_id)`` from a lark event.

        Returns ``None`` when the event is malformed or carries no message.
        For ``text`` messages the human-readable text is decoded from the
        content JSON; other message types yield their raw content string so
        nothing is silently dropped.
        """
        data = getattr(event, "event", None)
        if data is None:
            return None
        msg = getattr(data, "message", None)
        if msg is None:
            return None
        sender = getattr(data, "sender", None)

        chat_id = getattr(msg, "chat_id", None) or ""
        msg_id = getattr(msg, "message_id", None) or ""
        message_type = getattr(msg, "message_type", None) or ""
        content = getattr(msg, "content", None) or ""
        text = FeishuChannel._extract_text(message_type, content)
        sender_id = FeishuChannel._extract_sender_id(sender)
        return chat_id, msg_id, text, sender_id

    @staticmethod
    def _extract_text(message_type: str, content: str) -> str:
        if not content:
            return ""
        if message_type == "text":
            try:
                return json.loads(content).get("text", "") or ""
            except (ValueError, TypeError):
                return content
        # Non-text messages: pass the raw content through as a string.
        return content

    @staticmethod
    def _extract_sender_id(sender: Any) -> str:
        if sender is None:
            return ""
        sender_id = getattr(sender, "sender_id", None)
        if sender_id is None:
            return ""
        # open_id is the standard cross-app user identifier in Feishu events;
        # fall back to the app-scoped user_id / union_id if absent.
        for attr in ("open_id", "user_id", "union_id"):
            value = getattr(sender_id, attr, None)
            if value:
                return value
        return ""

    # ------------------------------------------------------------------ #
    # Extended parsing (M3-A: group chat @mention support)
    # ------------------------------------------------------------------ #

    @staticmethod
    def parse_event_extended(
        event: P2ImMessageReceiveV1,
        app_id: str = "",
    ) -> ChatMessage | None:
        """Extract a :class:`ChatMessage` from a lark event, including group
        chat @mention info.

        Returns ``None`` when the event is malformed or carries no message.
        The ``clean_text`` field strips the bot's @mention prefix from the
        user text so downstream handlers never see raw mention placeholders.
        """
        data = getattr(event, "event", None)
        if data is None:
            return None
        msg = getattr(data, "message", None)
        if msg is None:
            return None
        sender = getattr(data, "sender", None)

        chat_id = getattr(msg, "chat_id", None) or ""
        msg_id = getattr(msg, "message_id", None) or ""
        message_type = getattr(msg, "message_type", None) or ""
        content = getattr(msg, "content", None) or ""
        chat_type = getattr(msg, "chat_type", None) or "p2p"
        text = FeishuChannel._extract_text(message_type, content)
        sender_id = FeishuChannel._extract_sender_id(sender)

        # Parse mentions (lark-oapi Mention objects -> base Mention).
        raw_mentions = getattr(msg, "mentions", None) or []
        mentions: list[Mention] = []
        is_mentioned = False
        for m in raw_mentions:
            mention = Mention(
                key=getattr(m, "key", None) or "",
                name=getattr(m, "name", None) or "",
                id=getattr(m, "id", None) or "",
                id_type=getattr(m, "id_type", None) or "",
            )
            mentions.append(mention)
            # Bot mentioned when id_type == "app_id" and the id matches.
            if mention.id_type == "app_id" and mention.id == app_id:
                is_mentioned = True

        # Clean text without the bot @mention prefix.
        clean_text = FeishuChannel._strip_bot_mention(text, mentions, app_id)

        return ChatMessage(
            chat_id=chat_id,
            msg_id=msg_id,
            text=text,
            sender_id=sender_id,
            chat_type=chat_type or "p2p",
            mentions=mentions,
            is_mentioned=is_mentioned,
            clean_text=clean_text,
        )

    @staticmethod
    def _strip_bot_mention(text: str, mentions: list[Mention], app_id: str) -> str:
        """Strip the bot's @mention placeholder from the beginning of *text*.

        In Feishu group chat, when a user @mentions the bot, the text contains
        a key placeholder (e.g. ``@_user_1``) at the beginning. This method
        removes that prefix so the downstream handler gets clean user input.
        """
        bot_key = None
        for m in mentions:
            if m.id_type == "app_id" and m.id == app_id:
                bot_key = m.key
                break

        if bot_key is None:
            return text

        # key may or may not carry the '@' prefix; handle both.
        prefix = bot_key if bot_key.startswith("@") else f"@{bot_key}"
        if text.startswith(prefix):
            return text[len(prefix) :].lstrip()
        return text

    def _on_receive(self, event: P2ImMessageReceiveV1) -> None:
        """lark (sync) event callback -> parse -> filter -> dispatch to handler.

        Runs on lark's WebSocket thread; async handlers are scheduled back onto
        the channel's event loop via :func:`asyncio.run_coroutine_threadsafe`.

        Group chat behaviour:
        * Only messages that @mention the current bot are forwarded.
        * Un-@mentioned group messages are silently dropped.
        * The text passed to the handler is ``clean_text`` (bot @mention prefix
          stripped) so the engine never sees raw mention placeholders.

        Private (p2p) messages are handled as before (no filtering).
        """
        parsed = self.parse_event_extended(event, self.app_id)
        if parsed is None:
            logger.debug("FeishuChannel: dropped unparseable event")
            return
        if self._handler is None:
            logger.debug("FeishuChannel: no handler registered; dropping message %s", parsed.msg_id)
            return

        # Group chat: only process when the bot is @mentioned.
        if parsed.chat_type == "group":
            if not parsed.is_mentioned:
                logger.debug(
                    "FeishuChannel: group msg=%s without bot @mention; ignoring",
                    parsed.msg_id,
                )
                return
            text = parsed.clean_text
        else:
            text = parsed.text

        logger.info(
            "FeishuChannel: inbound msg=%s chat=%s type=%s sender=%s",
            parsed.msg_id,
            parsed.chat_id,
            parsed.chat_type,
            parsed.sender_id,
        )
        try:
            result = self._handler(parsed.chat_id, parsed.msg_id, text, parsed.sender_id)
        except Exception:
            logger.exception("FeishuChannel: inbound handler raised")
            return

        if inspect.isawaitable(result):
            self._schedule_async(result)

    def _schedule_async(self, coro: Awaitable[None]) -> None:
        """Schedule an awaitable handler result on the channel's event loop.

        The returned concurrent-future is given a done-callback so that an
        exception raised inside the coroutine *body* is logged instead of being
        silently swallowed. The ``try/except`` in :meth:`_on_receive` only sees
        errors raised when the coroutine is created (calling an ``async def``
        returns a coroutine without running its body); errors raised while the
        body runs are stored on the future returned by
        :func:`asyncio.run_coroutine_threadsafe` and, without a done-callback,
        would never surface.
        """
        loop = self._loop
        if loop is not None and loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
            fut.add_done_callback(self._log_async_handler_error)
        else:
            # No running loop captured (e.g. direct sync invocation in tests).
            try:
                asyncio.run(coro)  # type: ignore[arg-type]
            except RuntimeError:
                logger.warning("FeishuChannel: no event loop to run async handler; dropping")
                coro.close()  # type: ignore[attr-defined]

    @staticmethod
    def _log_async_handler_error(fut: Any) -> None:
        """Done-callback: log an exception raised inside an async handler body."""
        if fut.cancelled():
            return
        exc = fut.exception()
        if exc is not None:
            logger.error("FeishuChannel: async inbound handler raised", exc_info=exc)

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    async def start(self) -> None:
        """Open the WebSocket long connection and begin dispatching events."""
        if not self.app_id or not self.app_secret:
            raise ValueError("FeishuChannel requires FEISHU_APP_ID and FEISHU_APP_SECRET")

        # Capture the running loop so lark-thread callbacks can hop back to it.
        self._loop = asyncio.get_running_loop()

        if self._client is None:
            self._client = (
                lark.Client.builder()
                .app_id(self.app_id)
                .app_secret(self.app_secret)
                .log_level(self._log_level)
                .build()
            )

        if self._ws_client is None:
            dispatcher = (
                lark.EventDispatcherHandler.builder("", "")
                .register_p2_im_message_receive_v1(self._on_receive)
                .register_p2_card_action_trigger(self._on_card_action)
                .build()
            )
            self._ws_client = lark.ws.Client(
                self.app_id,
                self.app_secret,
                event_handler=dispatcher,
                log_level=self._log_level,
            )

        # lark's ws.Client.start() blocks the calling thread running an event
        # loop. Run it on a dedicated daemon thread with its OWN loop (bound to
        # _lark_ws_client.loop via the per-thread proxy) so the bridge loop stays
        # free and N channels don't share lark's singleton loop.
        self._ws_thread = threading.Thread(
            target=self._run_ws_loop, name="feishu-ws", daemon=True
        )
        self._ws_thread.start()
        logger.info("FeishuChannel.start() app_id=%s (ws thread running)", self.app_id)

    def _run_ws_loop(self) -> None:
        """Run the WS client on a dedicated event loop owned by this thread.

        Creates a fresh loop, binds it to the lark loop proxy (so lark's internal
        ``loop.run_until_complete`` / ``loop.create_task`` calls target *this*
        loop), then blocks in ``ws.Client.start()`` for the connection lifetime.
        """
        ws_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(ws_loop)
        _lark_ws_client.loop.bind(ws_loop)
        self._ws_loop = ws_loop
        try:
            self._ws_client.start()
        except Exception:
            logger.exception("FeishuChannel: ws loop exited app_id=%s", self.app_id)
        finally:
            try:
                ws_loop.close()
            except Exception:
                logger.debug("FeishuChannel: ws loop close raised", exc_info=True)

    async def stop(self) -> None:
        """Best-effort shutdown of the WebSocket connection and its loop."""
        ws = self._ws_client
        ws_loop = self._ws_loop
        if ws is not None and ws_loop is not None and ws_loop.is_running():
            disconnect = getattr(ws, "_disconnect", None)
            if callable(disconnect):
                try:
                    # _disconnect is a coroutine bound to the WS loop (its
                    # asyncio.Lock lives there), so run it on that loop, not the
                    # bridge loop.
                    fut = asyncio.run_coroutine_threadsafe(disconnect(), ws_loop)
                    fut.result(timeout=5)
                except Exception:
                    logger.debug("FeishuChannel: ws disconnect raised", exc_info=True)
            # Break start()'s run_until_complete(_select()) so the WS thread
            # exits. lark logs a harmless "connect failed" for this stop.
            try:
                ws_loop.call_soon_threadsafe(ws_loop.stop)
            except Exception:
                logger.debug("FeishuChannel: ws loop stop raised", exc_info=True)
        self._ws_thread = None
        self._ws_loop = None
        logger.info("FeishuChannel.stop()")

    # ------------------------------------------------------------------ #
    # Outbound
    # ------------------------------------------------------------------ #

    async def send_reply(
        self,
        chat_id: str,
        text: str,
        card: dict[str, Any] | None = None,
    ) -> None:
        """Send a text reply, or an interactive card when ``card`` is given.

        Raises :class:`ChannelError` when Feishu rejects the message, so the
        engine can retry delivery instead of silently dropping the reply.
        """
        if self._client is None:
            raise RuntimeError("FeishuChannel.send_reply() called before start()")

        if card is not None:
            msg_type, content = "interactive", json.dumps(card, ensure_ascii=False)
        else:
            msg_type, content = "text", json.dumps({"text": text}, ensure_ascii=False)

        request = (
            CreateMessageRequest.builder()
            .receive_id_type(self.receive_id_type)
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(chat_id)
                .msg_type(msg_type)
                .content(content)
                .build()
            )
            .build()
        )

        # lark's client call is synchronous (blocking HTTP); offload it.
        response = await asyncio.to_thread(self._client.im.v1.message.create, request)
        if not response.success():
            code = getattr(response, "code", "?")
            msg = getattr(response, "msg", "?")
            logger.error("FeishuChannel: send_reply failed code=%s msg=%s", code, msg)
            raise ChannelError(f"send_reply failed code={code} msg={msg}")
        logger.info("FeishuChannel: sent %s to chat=%s", msg_type, chat_id)
