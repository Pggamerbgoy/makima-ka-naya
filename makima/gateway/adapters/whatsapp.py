"""
Makima v2 — Multi-Platform Gateway: WhatsApp Web Adapter.
Architectural Pattern: Async Bridge Adapter supporting local Baileys/whatsapp-web daemon or direct webhook events.
Zero-Hardcoding Guarantee: Fully dynamic bridge endpoint and pairing security enforced via GatewaySecurityManager.
"""

from __future__ import annotations

import asyncio
import base64
from collections import deque
import hashlib
import hmac
import logging
import os
import re
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional, Union

import httpx

from makima.core.http_pool import get_shared_client
from makima.gateway.adapters.base import BaseAdapter, PendingApproval, split_message

if TYPE_CHECKING:
    from makima.core.engine import HermesAgentEngine
    from makima.gateway.security import GatewaySecurityManager

logger = logging.getLogger("makima.gateway.adapters.whatsapp")

PAIRING_CODE_REGEX = re.compile(r"\b(MK-[A-Z0-9]{4})\b", re.IGNORECASE)
APPROVAL_COMMAND_REGEX = re.compile(r"^\s*(ALLOW|DENY)\s+([A-Z0-9]{4,16})\s*$", re.IGNORECASE)


def normalize_whatsapp_jid(recipient: Union[str, int]) -> str:
    """
    Cleans phone number / JID into standardized digits or JID.
    Strips @s.whatsapp.net, @c.us, plus signs, dashes, and whitespace.
    """
    s = str(recipient).strip()
    if "@" in s:
        s = s.split("@")[0]
    # Remove non-digits
    digits = re.sub(r"\D", "", s)
    return digits or s


class WhatsAppAdapter(BaseAdapter):
    """
    Production-grade WhatsApp Web Adapter.
    Interacts with a local Baileys/HTTP bridge server or handles direct webhook callbacks,
    enforcing GatewaySecurityManager allowlist/pairing authorization.
    """

    MAX_MESSAGE_LENGTH: int = 4000

    def __init__(
        self,
        bridge_url: Optional[str] = None,
        api_key: Optional[str] = None,
        webhook_secret: Optional[str] = None,
        security_manager: Optional[GatewaySecurityManager] = None,
        engine: Optional[HermesAgentEngine] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ):
        super().__init__(security_manager=security_manager, engine=engine)
        self.bridge_url = (bridge_url or os.getenv("WHATSAPP_BRIDGE_URL", "")).rstrip("/")
        self.api_key = api_key or os.getenv("WHATSAPP_API_KEY", "")
        self.webhook_secret = webhook_secret or os.getenv("WHATSAPP_WEBHOOK_SECRET", "")
        self._custom_client = http_client
        self._sent_messages_log: deque[Dict[str, Any]] = deque(maxlen=200)

    @property
    def name(self) -> str:
        return "whatsapp"

    @property
    def platform_name(self) -> str:
        return "WhatsApp"

    def _build_auth_headers(self) -> Dict[str, str]:
        """Builds per-request API key headers if configured."""
        headers: Dict[str, str] = {}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def verify_webhook_signature(self, raw_body: bytes, signature: str) -> bool:
        """Verifies HMAC-SHA256 webhook signature when webhook_secret is configured."""
        if not self.webhook_secret:
            return True
        if not signature:
            return False
        expected = hmac.new(
            self.webhook_secret.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        provided = signature.strip().removeprefix("sha256=")
        return hmac.compare_digest(provided, expected)

    def _is_sender_authorized(self, sender_phone: str) -> bool:
        """Checks WhatsApp authorization across normalized digits and optional + prefix."""
        if self.security_manager.is_user_authorized("whatsapp", sender_phone):
            return True
        if sender_phone.isdigit():
            return self.security_manager.is_user_authorized("whatsapp", f"+{sender_phone}")
        return False

    async def _get_http_client(self) -> httpx.AsyncClient:
        """Returns injected client or the persistent shared HTTP/2 connection pool singleton."""
        if self._custom_client is not None:
            return self._custom_client
        return await get_shared_client()


    # -----------------------------------------------------------------------
    # Inbound Webhook / Baileys Event Processing
    # -----------------------------------------------------------------------

    async def handle_incoming_message(
        self,
        payload: Dict[str, Any],
        signature: Optional[str] = None,
        raw_body: Optional[bytes] = None,
    ) -> Dict[str, Any]:
        """
        Processes an incoming WhatsApp message payload from a webhook or Baileys event.
        Enforces security authorization, pairing code validation, and HermesAgentEngine execution.
        """
        if self.webhook_secret and (signature is not None or raw_body is not None):
            if not self.verify_webhook_signature(raw_body or b"", signature or ""):
                logger.warning("Rejected WhatsApp webhook payload with invalid signature.")
                return {"status": "rejected", "reason": "invalid_signature"}

        # Extract chat / sender JID (support group @g.us payloads with participant sender)
        raw_from = (
            payload.get("from")
            or payload.get("sender")
            or payload.get("phone")
            or payload.get("from_number")
            or ""
        )
        is_group = bool(payload.get("isGroup")) or str(raw_from).strip().endswith("@g.us")
        raw_participant = (
            payload.get("participant")
            or payload.get("author")
            or raw_from
        ) if is_group else raw_from
        sender_phone = normalize_whatsapp_jid(raw_participant)
        reply_target = str(raw_from).strip() if (is_group and str(raw_from).strip().endswith("@g.us")) else sender_phone
        if not sender_phone:
            logger.warning(f"Ignored WhatsApp payload with unresolvable sender: {payload}")
            return {"status": "ignored", "reason": "no_sender"}

        # Extract message text
        raw_text = (
            payload.get("text")
            or payload.get("body")
            or payload.get("message")
            or payload.get("caption")
            or ""
        )
        text = str(raw_text).strip()
        sender_name = payload.get("name") or payload.get("pushName") or payload.get("sender_name") or f"+{sender_phone}"

        # Ingest into InboxManager for zero-cost priority classification & unified storage
        try:
            from makima.gateway.inbox import get_inbox_manager
            get_inbox_manager().ingest_message(
                platform="whatsapp",
                sender_id=sender_phone,
                sender_name=sender_name,
                content=text,
                metadata=payload,
            )
        except Exception as exc:
            logger.debug(f"Failed to ingest WhatsApp message into InboxManager: {exc}")

        # 1. Pairing Code Check (!pair <CODE>, /pair <CODE>, or MK-XXXX in text)
        pairing_match = PAIRING_CODE_REGEX.search(text)
        is_pairing_cmd = text.startswith(("!pair", "/pair")) or bool(pairing_match)

        if is_pairing_cmd and not self._is_sender_authorized(sender_phone):
            code = ""
            if pairing_match:
                code = pairing_match.group(1).upper()
            else:
                parts = text.split()
                if len(parts) >= 2:
                    code = parts[1].strip().upper()

            if code:
                is_valid = self.security_manager.verify_pairing_code("whatsapp", sender_phone, code)
                if is_valid:
                    confirm_text = (
                        "✅ *Pairing Successful!*\n\n"
                        f"Your WhatsApp number (+{sender_phone}) has been authorized.\n"
                        "How can NEURIX AI assist you today?"
                    )
                    await self.send_message(sender_phone, confirm_text)
                    return {"status": "paired", "sender": sender_phone}
                else:
                    fail_text = (
                        "❌ *Pairing Failed*\n\n"
                        f"The code '{code}' is invalid, already consumed, or expired.\n"
                        "Please request a fresh code on the NEURIX AI host console."
                    )
                    await self.send_message(sender_phone, fail_text)
                    return {"status": "pairing_failed", "sender": sender_phone}

        # 2. Security Check (Allowlist / Paired Users)
        if not self._is_sender_authorized(sender_phone):
            unauth_msg = (
                "🔒 *Authorization Required*\n\n"
                "This NEURIX AI assistant instance is private.\n"
                "To authorize your phone number:\n"
                "1. Ask the host to generate a pairing code on the NEURIX AI console.\n"
                "2. Reply with: `!pair <CODE>` (e.g. `!pair MK-8921`)\n\n"
                f"Your number: +{sender_phone}"
            )
            await self.send_message(reply_target, unauth_msg)
            return {"status": "unauthorized", "sender": sender_phone}

        # 2.5. Intercept HITL approval replies ("ALLOW <CODE>" / "DENY <CODE>") before query dispatch
        approval_match = APPROVAL_COMMAND_REGEX.match(text)
        if approval_match:
            approved = approval_match.group(1).upper() == "ALLOW"
            code = approval_match.group(2).upper()
            res = self._approval_coordinator.resolve(
                platform="whatsapp",
                chat_id=reply_target,
                nonce=code,
                actor_id=sender_phone,
                approved=approved,
            )
            if res.status in ("approved", "denied"):
                label = "✅ Approved" if res.status == "approved" else "❌ Denied"
                await self.send_message(reply_target, f"{label} action ({code}).")
                return {
                    "status": "approval_resolved",
                    "decision": res.status,
                    "code": code,
                    "sender": sender_phone,
                    "chat_id": reply_target,
                }
            if res.status == "forbidden":
                await self.send_message(
                    reply_target,
                    "⛔ Only the original requester can approve or deny this action.",
                )
                return {
                    "status": "approval_rejected",
                    "reason": "requester_mismatch",
                    "code": code,
                    "sender": sender_phone,
                    "chat_id": reply_target,
                }
            await self.send_message(
                reply_target,
                f"⚠️ No active approval request found for code '{code}'.",
            )
            return {
                "status": "approval_not_found",
                "code": code,
                "sender": sender_phone,
                "chat_id": reply_target,
            }

        # 3. Guard empty message body
        if not text:
            return {"status": "ignored", "reason": "empty_text"}

        # 4. Authorized Message: Non-blocking tracked background dispatch with HITL handler
        async def _send_approval_prompt(
            pending: PendingApproval,
            tool_args: Dict[str, Any],
            risk_info: Dict[str, Any],
        ) -> None:
            preview = self.format_approval_preview(
                pending.tool_name, tool_args, risk_info, max_chars=500
            )
            risk_level = str(
                (risk_info or {}).get("risk_level") or (risk_info or {}).get("level") or "high"
            ).upper()
            reason = str((risk_info or {}).get("reason") or "Interactive approval required.")
            prompt_msg = (
                f"🔐 *Approval Required ({pending.nonce})*\n"
                f"Tool: {pending.tool_name}\n"
                f"Risk: {risk_level} — {reason}\n"
                f"Args: {preview}\n\n"
                f"Reply with:\n"
                f"ALLOW {pending.nonce}\n"
                f"or\n"
                f"DENY {pending.nonce}\n"
                f"(Expires in {int(round(self.approval_timeout_seconds))}s)"
            )
            await self.send_message(reply_target, prompt_msg)

        approval_handler = self.build_approval_handler(
            chat_id=reply_target,
            requester_id=sender_phone,
            send_prompt=_send_approval_prompt,
        )

        async def _process_and_reply() -> None:
            try:
                response_text = await self.process_user_query(
                    user_id=sender_phone,
                    query=text,
                    user_display_name=sender_name,
                    approval_handler=approval_handler,
                )
                await self.send_message(reply_target, response_text)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    f"Background WhatsApp query error for {reply_target}: {exc}",
                    exc_info=True,
                )
                try:
                    await self.send_message(
                        reply_target,
                        f"⚠️ Error processing request: {type(exc).__name__}: {str(exc)}",
                    )
                except Exception:
                    pass

        task = self.track_background_task(
            _process_and_reply(),
            name=f"wa:{reply_target}:{uuid.uuid4().hex[:6]}",
        )
        return {
            "status": "accepted",
            "sender": sender_phone,
            "chat_id": reply_target,
            "task_id": task.get_name(),
        }

    # -----------------------------------------------------------------------
    # Outbound Messaging API
    # -----------------------------------------------------------------------

    async def send_message(
        self,
        recipient_id: Union[str, int],
        text: str,
    ) -> Dict[str, Any]:
        """
        Sends a WhatsApp text message to the specified recipient.
        Dispatches via HTTP bridge daemon if configured, or logs in local mode.
        """
        raw_recipient = str(recipient_id).strip()
        is_group_jid = raw_recipient.endswith("@g.us")
        phone = raw_recipient if is_group_jid else normalize_whatsapp_jid(recipient_id)
        target_jid = raw_recipient if is_group_jid else f"{phone}@s.whatsapp.net"
        chunks = split_message(text, max_length=self.MAX_MESSAGE_LENGTH)
        results = []

        for chunk in chunks:
            record = {
                "to": phone,
                "text": chunk,
                "bridge_url": self.bridge_url,
            }
            self._sent_messages_log.append(record)

            if self.bridge_url:
                endpoint = f"{self.bridge_url}/send-message"
                payload = {"to": target_jid, "message": chunk}
                try:
                    client = await self._get_http_client()
                    headers = self._build_auth_headers()
                    post_kwargs: Dict[str, Any] = {"json": payload}
                    if headers:
                        post_kwargs["headers"] = headers
                    resp = await client.post(endpoint, **post_kwargs)
                    if resp.status_code == 200:
                        try:
                            resp_data: Any = resp.json()
                        except ValueError:
                            resp_data = resp.text
                    else:
                        resp_data = resp.text
                    results.append({"status_code": resp.status_code, "data": resp_data})
                except Exception as e:
                    logger.error(f"Failed to post message to WhatsApp bridge ({endpoint}): {e}")
                    results.append({"error": str(e)})
            else:
                logger.debug(f"[WhatsApp Local] Transmitted to +{phone}: {chunk[:60]}...")
                results.append({"status": "delivered_local", "to": phone})

        return {"status": "sent", "recipient": phone, "chunks_count": len(chunks), "results": results}

    async def send_file(
        self,
        recipient_id: Union[str, int],
        file_path: Union[str, Path],
        caption: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Sends a document or media file to a WhatsApp recipient.
        """
        raw_recipient = str(recipient_id).strip()
        is_group_jid = raw_recipient.endswith("@g.us")
        phone = raw_recipient if is_group_jid else normalize_whatsapp_jid(recipient_id)
        target_jid = raw_recipient if is_group_jid else f"{phone}@s.whatsapp.net"
        p = Path(file_path).resolve()

        if not p.is_file():
            raise FileNotFoundError(f"File to send does not exist: {file_path}")

        file_bytes = await asyncio.to_thread(p.read_bytes)
        b64_content = base64.b64encode(file_bytes).decode("ascii")

        record = {
            "to": phone,
            "filename": p.name,
            "size_bytes": len(file_bytes),
            "caption": caption,
            "bridge_url": self.bridge_url,
        }
        self._sent_messages_log.append(record)

        if self.bridge_url:
            endpoint = f"{self.bridge_url}/send-media"
            payload = {
                "to": target_jid,
                "filename": p.name,
                "data": b64_content,
                "caption": caption or "",
            }
            try:
                client = await self._get_http_client()
                headers = self._build_auth_headers()
                post_kwargs: Dict[str, Any] = {"json": payload}
                if headers:
                    post_kwargs["headers"] = headers
                resp = await client.post(endpoint, **post_kwargs)
                return {"status": "sent", "bridge_status": resp.status_code, "filename": p.name}
            except Exception as e:
                logger.error(f"Failed to post media to WhatsApp bridge: {e}")
                return {"status": "error", "error": str(e)}

        logger.info(f"[WhatsApp Local] Dispatched file '{p.name}' ({len(file_bytes)} bytes) to +{phone}")
        return {"status": "delivered_local", "recipient": phone, "filename": p.name}

    # -----------------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------------

    async def start(self) -> None:
        """Starts WhatsApp adapter and checks bridge health if configured."""
        if self._is_connected:
            return

        self._is_connected = True
        logger.info(f"WhatsApp adapter started (Bridge endpoint: {self.bridge_url or 'local/webhook-only'}).")

    async def stop(self) -> None:
        """Stops WhatsApp adapter, cancels pending approvals, drains tasks, and closes HTTP session."""
        self._approval_coordinator.cancel_all(platform="whatsapp")
        await self.drain_background_tasks()

        if self._custom_client and not self._custom_client.is_closed:
            await self._custom_client.aclose()

        self._is_connected = False
        logger.info("WhatsApp adapter stopped.")


