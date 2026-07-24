"""Feishu (Lark) channel adapter.

Wraps the Feishu bot SDK (``lark-oapi``) to receive inbound messages over a
WebSocket long connection and send outbound replies through the ``im/v1`` REST
API. No public address is required: the SDK dials out to Feishu and keeps the
connection alive, so the bridge can run behind NAT.

Inbound path
------------
``start()`` builds a ``lark.ws.Client`` and runs its blocking ``start()`` on a
daemon thread. The SDK parses events and calls the registered
``im.message.receive_v1`` handler (:meth:`_on_lark_receive`) on that thread; the
handler parses out ``(chat_id, msg_id, text, sender_id)`` and schedules the
async user handler onto the bridge's event loop with
``asyncio.run_coroutine_threadsafe``.

Outbound path
-------------
``send_reply()`` builds an ``im/v1`` message request and POSTs it through a
``lark.Client``. The blocking SDK call is dispatched to a worker thread via
``asyncio.to_thread`` so it never stalls the event loop.

Secrets
-------
App credentials are injected through the constructor (sourced from environment
variables by the caller, e.g. :mod:`hermes_feishu.config`) and are never read
from disk or logged at INFO here.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from dataclasses import dataclass
from typing import Any

import lark_oapi as lark
from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

from .base import Channel, MessageHandler

logger = logging.getLogger(__name__)

#: ``receive_id_type`` used when sending replies. We reply into the same chat a
#: message originated from, so the receive id is the ``chat_id``.
RECEIVE_ID_TYPE = "chat_id"


@dataclass
class SendParams:
    """Normalized parameters for a single outbound Feishu message."""

    receive_id_type: str
    receive_id: str
    msg_type: str
    content: str


class FeishuChannel(Channel):
    """Feishu bot channel adapter."""

    name = "feishu"

    def __init__(self, app_id: str, app_secret: str) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self._handler: MessageHandler | None = None
        self._client: lark.Client | None = None
        self._ws_client: Any | None = None
        self._dispatcher: Any | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws_thread: threading.Thread | None = None

    # -- Channel interface ------------------------------------------------

    async def on_message(self, handler: MessageHandler) -> None:
        """Register the inbound message handler."""
        self._handler = handler
        logger.debug("FeishuChannel inbound handler registered.")

    async def start(self) -> None:
        """Start the WebSocket long connection and begin dispatching events."""
        if not self.app_id or not self.app_secret:
            raise RuntimeError(
                "FeishuChannel requires FEISHU_APP_ID and FEISHU_APP_SECRET; got empty credentials."
            )
        self._loop = asyncio.get_running_loop()
        self._client = self._build_client()
        self._dispatcher = self._build_dispatcher()
        self._ws_client = lark.ws.Client(
            self.app_id,
            self.app_secret,
            event_handler=self._dispatcher,
            log_level=lark.LogLevel.INFO,
        )
        self._ws_thread = threading.Thread(
            target=self._ws_client.start,
            name="feishu-ws",
            daemon=True,
        )
        self._ws_thread.start()
        logger.info("FeishuChannel.start() app_id=%s ws thread running", self.app_id)

    async def stop(self) -> None:
        """Stop receiving and release resources (best-effort)."""
        ws = self._ws_client
        if ws is not None:
            # lark-oapi's ws client has no public close hook; fall back to its
            # internal disconnector when present so auto-reconnect stops.
            disconnect = getattr(ws, "_disconnect", None)
            if callable(disconnect):
                try:
                    disconnect()
                except Exception:  # pragma: no cover - defensive
                    logger.exception("FeishuChannel ws disconnect raised")
        thread = self._ws_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        logger.info("FeishuChannel.stop()")

    async def send_reply(
        self,
        chat_id: str,
        text: str,
        card: dict[str, Any] | None = None,
    ) -> None:
        """Send a text or card reply to ``chat_id`` via the im/v1 messages API."""
        params = self.build_send_params(chat_id, text, card)
        # The SDK's create() is a blocking HTTP call; run it off the event loop.
        await asyncio.to_thread(self._send_sync, params)

    # -- Inbound path -----------------------------------------------------

    def _build_dispatcher(self) -> Any:
        """Build the lark-oapi event dispatcher bound to this channel."""
        return (
            lark.EventDispatcherHandler.builder("", "")
            .register_p2_im_message_receive_v1(self._on_lark_receive)
            .build()
        )

    def _on_lark_receive(self, event: Any) -> None:
        """Sync callback invoked by the lark ws client for each inbound message.

        Runs on the ws thread; parses the event and schedules the async user
        handler on the bridge's event loop.
        """
        try:
            parsed = self.parse_event(event)
        except Exception:  # pragma: no cover - defensive
            logger.exception("Failed to parse inbound Feishu event")
            return
        if parsed is None:
            return
        chat_id, msg_id, text, sender_id = parsed
        if self._handler is None:
            logger.warning("No inbound handler registered; dropping message %s", msg_id)
            return
        loop = self._loop
        if loop is None or not loop.is_running():
            logger.error("No running event loop; dropping message %s", msg_id)
            return
        asyncio.run_coroutine_threadsafe(self._handler(chat_id, msg_id, text, sender_id), loop)

    @staticmethod
    def parse_event(event: Any) -> tuple[str, str, str, str] | None:
        """Extract ``(chat_id, msg_id, text, sender_id)`` from a lark event.

        Returns ``None`` when the event is malformed or is not a text message
        (non-text types are not surfaced to the engine in M1-B).
        """
        evt = getattr(event, "event", None)
        if evt is None:
            return None
        message = getattr(evt, "message", None)
        sender = getattr(evt, "sender", None)
        if message is None or sender is None:
            return None
        sender_id_obj = getattr(sender, "sender_id", None)
        sender_id = getattr(sender_id_obj, "open_id", None) or ""
        text = FeishuChannel._extract_text(message.message_type, message.content)
        if text is None:
            logger.debug(
                "Skipping non-text message %s (type=%s)",
                getattr(message, "message_id", "?"),
                message.message_type,
            )
            return None
        return message.chat_id or "", message.message_id or "", text, sender_id

    @staticmethod
    def _extract_text(message_type: str | None, content: str | None) -> str | None:
        """Return the plain text from a text message's content JSON, else None."""
        if message_type != "text":
            return None
        if not content:
            return ""
        try:
            return json.loads(content).get("text", "")
        except (json.JSONDecodeError, TypeError):
            return None

    # -- Outbound path ----------------------------------------------------

    @staticmethod
    def build_send_params(
        chat_id: str,
        text: str,
        card: dict[str, Any] | None = None,
    ) -> SendParams:
        """Compute the im/v1 send parameters for a reply (pure, testable)."""
        if card is not None:
            return SendParams(
                receive_id_type=RECEIVE_ID_TYPE,
                receive_id=chat_id,
                msg_type="interactive",
                content=json.dumps(card, ensure_ascii=False),
            )
        return SendParams(
            receive_id_type=RECEIVE_ID_TYPE,
            receive_id=chat_id,
            msg_type="text",
            content=json.dumps({"text": text}, ensure_ascii=False),
        )

    def _build_client(self) -> lark.Client:
        """Build the lark REST client used for outbound messages."""
        return lark.Client.builder().app_id(self.app_id).app_secret(self.app_secret).build()

    def _get_client(self) -> lark.Client:
        """Return the REST client, building it lazily on first use."""
        if self._client is None:
            self._client = self._build_client()
        return self._client

    @staticmethod
    def _build_request(params: SendParams) -> CreateMessageRequest:
        """Build the lark ``im/v1`` create-message request from ``params``."""
        return (
            CreateMessageRequest.builder()
            .receive_id_type(params.receive_id_type)
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(params.receive_id)
                .msg_type(params.msg_type)
                .content(params.content)
                .build()
            )
            .build()
        )

    def _send_sync(self, params: SendParams) -> None:
        """POST ``params`` through the im/v1 messages API (blocking)."""
        client = self._get_client()
        req = self._build_request(params)
        logger.debug("Feishu send_reply: chat=%s msg_type=%s", params.receive_id, params.msg_type)
        resp = client.im.v1.message.create(req)
        if not resp.success():
            log_id = None
            get_log_id = getattr(resp, "get_log_id", None)
            if callable(get_log_id):
                log_id = get_log_id()
            logger.error(
                "Feishu send_reply failed: code=%s msg=%s log_id=%s",
                resp.code,
                resp.msg,
                log_id,
            )
            raise RuntimeError(f"Feishu send_reply failed (code={resp.code}): {resp.msg}")
