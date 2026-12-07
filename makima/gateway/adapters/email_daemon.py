"""
Makima v2 — Multi-Platform Gateway: Email Adapter Daemon.
Architectural Pattern: Stdlib imaplib / smtplib asynchronous polling daemon with GatewaySecurityManager authorization.
Zero-Hardcoding Guarantee: Fully dynamic connection configuration via environment / MakimaConfig.
Library-First: Direct use of Python stdlib 'email', 'imaplib', 'smtplib', and 'ssl'.
"""

from __future__ import annotations

import asyncio
import email
import email.header
import email.utils
import hashlib
import imaplib
import logging
import os
import re
import smtplib
import ssl
import uuid
from email.message import EmailMessage
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Set, Tuple, Union

from makima.core.guardrails import sanitize_untrusted_html, strip_invisible_text
from makima.gateway.adapters.base import BaseAdapter, PendingApproval

if TYPE_CHECKING:
    from makima.core.engine import HermesAgentEngine
    from makima.gateway.security import GatewaySecurityManager

logger = logging.getLogger("makima.gateway.adapters.email")


PAIRING_CODE_REGEX = re.compile(r"\b(MK-[A-Z0-9]{4})\b", re.IGNORECASE)
_SUBJECT_APPROVAL_REGEX = re.compile(
    r"^\s*(?:(?:re|fw|fwd)\s*:\s*)*(ALLOW|DENY)\s+([A-Z0-9]{4,16})\s*$",
    re.IGNORECASE,
)
_BODY_APPROVAL_REGEX = re.compile(
    r"^\s*(ALLOW|DENY)\s+([A-Z0-9]{4,16})\s*$",
    re.IGNORECASE,
)
_QUOTE_STOP_PATTERNS = (
    re.compile(r"^On\s+.+?\s+wrote:\s*$", re.IGNORECASE),
    re.compile(r"^-{2,}\s*Original Message\s*-{2,}$", re.IGNORECASE),
    re.compile(r"^_{5,}\s*$"),
    re.compile(r"^From:\s+", re.IGNORECASE),
)


def _extract_email_approval_command(subject: str, body: str) -> Optional[Tuple[bool, str]]:
    """
    Extracts an ALLOW/DENY approval command from subject or unquoted top body lines.
    Stops scanning before quoted reply blocks (e.g. 'On ... wrote:', '--- Original Message ---', '>').
    """
    subj_match = _SUBJECT_APPROVAL_REGEX.match(subject or "")
    if subj_match:
        return subj_match.group(1).upper() == "ALLOW", subj_match.group(2).upper()

    for line in (body or "").splitlines():
        stripped = line.strip()
        if any(pat.match(stripped) for pat in _QUOTE_STOP_PATTERNS):
            break
        if not stripped or stripped.startswith(">"):
            continue
        body_match = _BODY_APPROVAL_REGEX.match(stripped)
        if body_match:
            return body_match.group(1).upper() == "ALLOW", body_match.group(2).upper()

    return None


def _decode_email_header(value: Any) -> str:
    """Decodes RFC 2047 MIME-encoded header values before stripping invisible characters."""
    raw = str(value or "")
    if not raw:
        return ""
    if "=?" not in raw:
        return strip_invisible_text(raw).strip()
    parts: List[str] = []
    try:
        for chunk, charset in email.header.decode_header(raw):
            if isinstance(chunk, bytes):
                enc = charset or "utf-8"
                try:
                    parts.append(chunk.decode(enc, errors="replace"))
                except LookupError:
                    parts.append(chunk.decode("utf-8", errors="replace"))
            else:
                parts.append(str(chunk))
        decoded = "".join(parts)
    except Exception:
        decoded = raw
    return strip_invisible_text(decoded).strip()


def _decode_email_part(part: Any) -> str:
    payload = part.get_payload(decode=True)
    if not payload:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except Exception:
        return payload.decode("utf-8", errors="replace")


def parse_email_message(raw_bytes: bytes) -> Dict[str, Any]:
    """
    Parses raw RFC822 email bytes into structured metadata and sanitized plain text content.
    Extracts From, Subject, Message-ID, decodes multipart or text/html bodies, strips
    hidden HTML elements/scripts, and removes invisible Unicode smuggling characters.
    """
    msg = email.message_from_bytes(raw_bytes)

    # 1. Headers (RFC 2047 decoded + sanitized of invisible formatting characters)
    from_raw = _decode_email_header(msg.get("From", ""))
    from_name, from_email = email.utils.parseaddr(from_raw)
    from_name = strip_invisible_text(from_name).strip()
    subject = _decode_email_header(msg.get("Subject", ""))
    message_id = _decode_email_header(msg.get("Message-ID", ""))

    # 2. Extract Body (Prefer text/plain, fallback cleanly to sanitized text/html)
    plain_text = ""
    html_text = ""
    if msg.is_multipart():
        for part in msg.walk():
            content_type = (part.get_content_type() or "").lower()
            content_disposition = str(part.get("Content-Disposition", "")).lower()
            if "attachment" in content_disposition:
                continue
            if content_type == "text/plain" and not plain_text:
                plain_text = _decode_email_part(part)
            elif content_type == "text/html" and not html_text:
                html_text = _decode_email_part(part)
    else:
        content_type = (msg.get_content_type() or "").lower()
        decoded = _decode_email_part(msg)
        if content_type == "text/html":
            html_text = decoded
        else:
            plain_text = decoded

    if plain_text.strip():
        if re.search(
            r"<(?:!doctype\s+html|html|head|body|div|p|span|table|script|style|iframe|svg)(?:\s|>|/)",
            plain_text,
            re.IGNORECASE,
        ):
            body_text = sanitize_untrusted_html(plain_text)
        else:
            body_text = strip_invisible_text(plain_text)
    elif html_text.strip():
        body_text = sanitize_untrusted_html(html_text)
    else:
        body_text = ""

    return {
        "from_raw": from_raw,
        "from_name": from_name,
        "from_email": from_email.lower().strip(),
        "subject": subject,
        "message_id": message_id,
        "body": body_text.strip(),
        "raw_message": msg,
    }


class EmailAdapter(BaseAdapter):
    """
    Production-grade Email Adapter operating as an IMAP polling / SMTP delivery daemon.
    Enforces sender email authorization and ephemeral pairing code verification.
    """

    def __init__(
        self,
        imap_host: Optional[str] = None,
        imap_port: Optional[int] = None,
        imap_ssl: bool = True,
        smtp_host: Optional[str] = None,
        smtp_port: Optional[int] = None,
        smtp_ssl: bool = False,
        smtp_starttls: bool = True,
        username: Optional[str] = None,
        password: Optional[str] = None,
        from_address: Optional[str] = None,
        poll_interval_seconds: float = 30.0,
        security_manager: Optional[GatewaySecurityManager] = None,
        engine: Optional[HermesAgentEngine] = None,
        imap_factory: Optional[Callable[[], Any]] = None,
        smtp_factory: Optional[Callable[[], Any]] = None,
    ):
        super().__init__(security_manager=security_manager, engine=engine)

        # Connection credentials (with dynamic fallback to environment)
        self.imap_host = imap_host or os.getenv("IMAP_SERVER") or os.getenv("IMAP_HOST") or "localhost"
        self.imap_port = imap_port or int(os.getenv("IMAP_PORT", "993"))
        self.imap_ssl = imap_ssl

        self.smtp_host = smtp_host or os.getenv("SMTP_SERVER") or os.getenv("SMTP_HOST") or "localhost"
        self.smtp_port = smtp_port or int(os.getenv("SMTP_PORT", "587"))
        self.smtp_ssl = smtp_ssl
        self.smtp_starttls = smtp_starttls

        self.username = username or os.getenv("EMAIL_USER") or os.getenv("EMAIL_USERNAME") or ""
        self.password = password or os.getenv("EMAIL_PASSWORD") or os.getenv("EMAIL_PASS") or ""
        self.from_address = from_address or os.getenv("EMAIL_FROM") or self.username or "makima@localhost"

        self.poll_interval = poll_interval_seconds
        self._imap_factory = imap_factory
        self._smtp_factory = smtp_factory

        self._poll_task: Optional[asyncio.Task] = None
        self._imap_lock: asyncio.Lock = asyncio.Lock()
        self._inflight_email_keys: Set[str] = set()
        self._stopping = False

    @property
    def name(self) -> str:
        return "email"

    @property
    def platform_name(self) -> str:
        return "Email"

    # -----------------------------------------------------------------------
    # Inbound Email Processing
    # -----------------------------------------------------------------------

    async def handle_incoming_email(
        self,
        raw_bytes: bytes,
        *,
        _parsed: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Parses and handles a single incoming email.
        Enforces security checks, validates pairing codes, intercepts HITL approval commands,
        dispatches queries to engine, and replies via SMTP with matching thread headers.
        """
        parsed = _parsed if _parsed is not None else parse_email_message(raw_bytes)
        sender_email = parsed["from_email"]
        subject = parsed["subject"]
        message_id = parsed["message_id"]
        body = parsed["body"]

        if not sender_email:
            logger.warning("Ignored email with unparseable sender address.")
            return {"status": "ignored", "reason": "no_sender"}

        reply_subject = f"Re: {subject}" if not subject.lower().startswith("re:") else subject

        # Ingest into InboxManager for zero-cost priority classification & unified storage
        try:
            from makima.gateway.inbox import get_inbox_manager
            get_inbox_manager().ingest_message(
                platform="email",
                sender_id=sender_email,
                sender_name=parsed.get("from_name") or sender_email,
                subject=subject,
                content=body,
                message_id=message_id,
                metadata={"message_id": message_id, "from_raw": parsed.get("from_raw", "")},
            )
        except Exception as exc:
            logger.debug(f"Failed to ingest Email into InboxManager: {exc}")

        # 1. Pairing Code Check (Look for MK-XXXX pattern in subject or body)
        pairing_match = PAIRING_CODE_REGEX.search(subject) or PAIRING_CODE_REGEX.search(body)
        if pairing_match and not self.security_manager.is_allowed(sender_email):
            submitted_code = pairing_match.group(1).upper()
            is_valid = self.security_manager.verify_pairing_code("email", sender_email, submitted_code)

            if is_valid:
                reply_text = (
                    "✅ **Pairing Successful!**\n\n"
                    f"Your email address ({sender_email}) has been permanently authorized.\n"
                    "You can now send requests and instructions directly to NEURIX AI by replying to this email."
                )
                await self.send_message(
                    recipient_id=sender_email,
                    text=reply_text,
                    subject=reply_subject,
                    in_reply_to=message_id,
                )
                return {"status": "paired", "sender": sender_email}
            else:
                fail_text = (
                    "❌ **Pairing Failed**\n\n"
                    f"The pairing code '{submitted_code}' is invalid, already consumed, or expired.\n"
                    "Please request a fresh code on the NEURIX AI host console."
                )
                await self.send_message(
                    recipient_id=sender_email,
                    text=fail_text,
                    subject=reply_subject,
                    in_reply_to=message_id,
                )
                return {"status": "pairing_failed", "sender": sender_email}

        # 2. Security Allowlist Check
        if not self.security_manager.is_allowed(sender_email):
            unauth_text = (
                "🔒 **Authorization Required**\n\n"
                "This NEURIX AI assistant instance is private.\n"
                "To authorize your email address:\n"
                "1. Ask the host to generate a pairing code on the NEURIX AI console.\n"
                "2. Reply to this email with your code (e.g. Subject: MK-4921).\n\n"
                f"Your address: {sender_email}"
            )
            await self.send_message(
                recipient_id=sender_email,
                text=unauth_text,
                subject=reply_subject,
                in_reply_to=message_id,
            )
            return {"status": "unauthorized", "sender": sender_email}

        # 2.5. Intercept HITL approval commands ("ALLOW <CODE>" / "DENY <CODE>") before query dispatch
        approval_cmd = _extract_email_approval_command(subject, body)
        if approval_cmd is not None:
            approved, code = approval_cmd
            res = self._approval_coordinator.resolve(
                platform="email",
                chat_id=sender_email,
                nonce=code,
                actor_id=sender_email,
                approved=approved,
            )
            if res.status in ("approved", "denied"):
                label = "✅ Approved" if res.status == "approved" else "❌ Denied"
                await self.send_message(
                    recipient_id=sender_email,
                    text=f"{label} action ({code}).",
                    subject=reply_subject,
                    in_reply_to=message_id,
                )
                return {
                    "status": "approval_resolved",
                    "decision": res.status,
                    "code": code,
                    "sender": sender_email,
                }
            if res.status == "forbidden":
                await self.send_message(
                    recipient_id=sender_email,
                    text="⛔ Only the original requester can approve or deny this action.",
                    subject=reply_subject,
                    in_reply_to=message_id,
                )
                return {
                    "status": "approval_rejected",
                    "reason": "requester_mismatch",
                    "code": code,
                    "sender": sender_email,
                }
            await self.send_message(
                recipient_id=sender_email,
                text=f"⚠️ No active approval request found for code '{code}'.",
                subject=reply_subject,
                in_reply_to=message_id,
            )
            return {
                "status": "approval_not_found",
                "code": code,
                "sender": sender_email,
            }

        # 3. Authorized Query: Dispatch to HermesAgentEngine with HITL approval handler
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
            prompt_text = (
                f"Approval Required ({pending.nonce})\n"
                f"Tool: {pending.tool_name}\n"
                f"Risk: {risk_level} — {reason}\n"
                f"Args: {preview}\n\n"
                f"Reply to this email with one of the following at the top of your reply:\n"
                f"ALLOW {pending.nonce}\n"
                f"DENY {pending.nonce}\n"
                f"(Expires in {int(round(self.approval_timeout_seconds))}s)"
            )
            await self.send_message(
                recipient_id=sender_email,
                text=prompt_text,
                subject=f"Approval Required ({pending.nonce}): {reply_subject}",
                in_reply_to=message_id,
            )

        approval_handler = self.build_approval_handler(
            chat_id=sender_email,
            requester_id=sender_email,
            send_prompt=_send_approval_prompt,
        )

        prompt = body or subject
        response_text = await self.process_user_query(
            user_id=sender_email,
            query=prompt,
            user_display_name=parsed["from_name"],
            approval_handler=approval_handler,
        )

        # 4. Reply via SMTP with Thread Continuity
        await self.send_message(
            recipient_id=sender_email,
            text=response_text,
            subject=reply_subject,
            in_reply_to=message_id,
        )

        return {
            "status": "success",
            "sender": sender_email,
            "subject": subject,
            "response_length": len(response_text),
        }

    # -----------------------------------------------------------------------
    # IMAP Polling Daemon
    # -----------------------------------------------------------------------

    def _get_imap_connection(self) -> Any:
        """Constructs an IMAP connection using configured credentials or mock factory."""
        if self._imap_factory:
            return self._imap_factory()

        if self.imap_ssl:
            client = imaplib.IMAP4_SSL(self.imap_host, self.imap_port)
        else:
            client = imaplib.IMAP4(self.imap_host, self.imap_port)

        if self.username and self.password:
            client.login(self.username, self.password)

        return client

    async def check_unseen_emails(
        self,
        mark_seen: bool = True,
        *,
        raise_on_error: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Connects via IMAP, searches for UNSEEN messages, processes each.
        Always fetches using non-destructive BODY.PEEK[] and only marks \\Seen
        after handle_incoming_email succeeds (when mark_seen=True).
        """
        results: List[Dict[str, Any]] = []

        def _fetch_sync():
            imap = self._get_imap_connection()
            try:
                imap.select("INBOX")
                status, search_data = imap.search(None, "UNSEEN")
                if status != "OK" or not search_data or not search_data[0]:
                    return []

                fetched_emails = []
                msg_ids = search_data[0].split()
                for mid in msg_ids:
                    f_status, f_data = imap.fetch(mid, "(BODY.PEEK[])")
                    if f_status == "OK" and f_data:
                        for part in f_data:
                            if isinstance(part, tuple) and len(part) >= 2:
                                fetched_emails.append((mid, part[1]))
                                break
                return fetched_emails
            finally:
                try:
                    imap.close()
                except Exception:
                    pass
                try:
                    imap.logout()
                except Exception:
                    pass

        def _mark_seen_sync(mids: List[Any]) -> None:
            if not mids:
                return
            imap = self._get_imap_connection()
            try:
                imap.select("INBOX")
                for mid in mids:
                    imap.store(mid, "+FLAGS", "\\Seen")
            finally:
                try:
                    imap.close()
                except Exception:
                    pass
                try:
                    imap.logout()
                except Exception:
                    pass

        try:
            async with self._imap_lock:
                fetched_emails = await asyncio.to_thread(_fetch_sync)

            priority_items: List[Tuple[Any, bytes, Dict[str, Any], str]] = []
            normal_items: List[Tuple[Any, bytes, Dict[str, Any], str]] = []
            batch_keys: Set[str] = set()

            for mid, raw_bytes in fetched_emails:
                parsed = parse_email_message(raw_bytes)
                dedup_key = parsed.get("message_id") or hashlib.sha256(raw_bytes).hexdigest()
                if dedup_key in self._inflight_email_keys or dedup_key in batch_keys:
                    continue
                batch_keys.add(dedup_key)

                sender_email = parsed.get("from_email") or ""
                is_priority_approval = bool(
                    sender_email
                    and self.security_manager.is_allowed(sender_email)
                    and _extract_email_approval_command(
                        parsed.get("subject", ""),
                        parsed.get("body", ""),
                    )
                    is not None
                )
                if is_priority_approval:
                    priority_items.append((mid, raw_bytes, parsed, dedup_key))
                else:
                    normal_items.append((mid, raw_bytes, parsed, dedup_key))

            immediate_seen_mids: List[Any] = []
            for mid, raw_bytes, parsed, _dedup_key in priority_items:
                res = await self.handle_incoming_email(raw_bytes, _parsed=parsed)
                if res:
                    results.append(res)
                    immediate_seen_mids.append(mid)

            if mark_seen and immediate_seen_mids:
                async with self._imap_lock:
                    await asyncio.to_thread(_mark_seen_sync, immediate_seen_mids)

            async def _run_email_task(
                m_id: Any,
                raw: bytes,
                p_data: Dict[str, Any],
                d_key: str,
            ) -> None:
                try:
                    res = await self.handle_incoming_email(raw, _parsed=p_data)
                    if res and mark_seen and not self._stopping:
                        async with self._imap_lock:
                            await asyncio.to_thread(_mark_seen_sync, [m_id])
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.error(
                        "Background email processing error for %s: %s",
                        p_data.get("from_email"),
                        exc,
                        exc_info=True,
                    )
                finally:
                    self._inflight_email_keys.discard(d_key)

            for mid, raw_bytes, parsed, dedup_key in normal_items:
                if self._stopping:
                    break
                self._inflight_email_keys.add(dedup_key)
                task = self.track_background_task(
                    _run_email_task(mid, raw_bytes, parsed, dedup_key),
                    name=f"email:{parsed.get('from_email') or 'unknown'}:{uuid.uuid4().hex[:6]}",
                )
                results.append(
                    {
                        "status": "accepted",
                        "sender": parsed.get("from_email", ""),
                        "subject": parsed.get("subject", ""),
                        "message_id": parsed.get("message_id", ""),
                        "task_id": task.get_name(),
                    }
                )
        except Exception as exc:
            if raise_on_error:
                raise
            logger.debug(f"IMAP poll error: {exc}")

        return results

    async def _poll_loop(self) -> None:
        """Continuous background task checking for new emails with exponential backoff on errors."""
        logger.info(f"Email adapter started polling every {self.poll_interval}s...")
        consecutive_errors = 0
        while not self._stopping:
            try:
                await self.check_unseen_emails(raise_on_error=True)
                consecutive_errors = 0
                sleep_s = self.poll_interval
            except Exception as e:
                consecutive_errors += 1
                sleep_s = min(self.poll_interval * (2 ** min(consecutive_errors, 5)), 300.0)
                logger.warning(f"Error in EmailAdapter poll loop (backing off {sleep_s:.1f}s): {e}")

            try:
                await asyncio.sleep(sleep_s)
            except asyncio.CancelledError:
                break

    # -----------------------------------------------------------------------
    # Outbound SMTP Delivery
    # -----------------------------------------------------------------------

    def _get_smtp_connection(self) -> Any:
        """Constructs an SMTP connection using configured settings or mock factory."""
        if self._smtp_factory:
            return self._smtp_factory()

        if self.smtp_ssl:
            client = smtplib.SMTP_SSL(self.smtp_host, self.smtp_port)
        else:
            client = smtplib.SMTP(self.smtp_host, self.smtp_port)
            if self.smtp_starttls:
                context = ssl.create_default_context()
                client.starttls(context=context)

        if self.username and self.password:
            client.login(self.username, self.password)

        return client

    async def send_message(
        self,
        recipient_id: Union[str, int],
        text: str,
        subject: str = "Message from Makima",
        in_reply_to: Optional[str] = None,
    ) -> Any:
        """
        Sends an email message via SMTP.

        Args:
            recipient_id: Destination email address.
            text: Body text of the email.
            subject: Email Subject header.
            in_reply_to: Optional Message-ID of the parent email for threading.
        """
        to_email = str(recipient_id).strip()

        msg = EmailMessage()
        msg["From"] = self.from_address
        msg["To"] = to_email
        msg["Subject"] = subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain="makima.local")

        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = in_reply_to

        msg.set_content(text)

        def _send_sync():
            smtp = self._get_smtp_connection()
            try:
                smtp.send_message(msg)
            finally:
                try:
                    smtp.quit()
                except Exception:
                    pass

        await asyncio.to_thread(_send_sync)
        logger.debug(f"Sent email to {to_email} with subject '{subject}'")
        return msg

    async def send_file(
        self,
        recipient_id: Union[str, int],
        file_path: Union[str, Path],
        caption: Optional[str] = None,
        subject: str = "File from Makima",
    ) -> Any:
        """Transmits an email with an attached file."""
        to_email = str(recipient_id).strip()
        p = Path(file_path).resolve()

        if not p.is_file():
            raise FileNotFoundError(f"File to attach does not exist: {file_path}")

        msg = MIMEMultipart()
        msg["From"] = self.from_address
        msg["To"] = to_email
        msg["Subject"] = subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain="makima.local")

        # Body caption
        body_text = caption or f"Attached file: {p.name}"
        msg.attach(MIMEText(body_text, "plain", "utf-8"))

        # Attachment
        file_bytes = await asyncio.to_thread(p.read_bytes)
        part = MIMEApplication(file_bytes, Name=p.name)
        part["Content-Disposition"] = f'attachment; filename="{p.name}"'
        msg.attach(part)

        def _send_sync():
            smtp = self._get_smtp_connection()
            try:
                smtp.send_message(msg)
            finally:
                try:
                    smtp.quit()
                except Exception:
                    pass

        await asyncio.to_thread(_send_sync)
        logger.info(f"Dispatched email with attachment '{p.name}' to {to_email}")
        return msg

    # -----------------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------------

    async def start(self) -> None:
        """Starts background email polling daemon."""
        if self._is_connected:
            return

        self._stopping = False
        self._is_connected = True
        self._poll_task = self.track_background_task(
            self._poll_loop(),
            name="email_poll_loop",
        )
        logger.info("Email adapter daemon started.")

    async def stop(self) -> None:
        """Halts email polling daemon, cancels pending approvals, and drains background tasks."""
        self._stopping = True
        self._approval_coordinator.cancel_all(platform="email")
        await self.drain_background_tasks()
        self._inflight_email_keys.clear()
        self._is_connected = False
        logger.info("Email adapter daemon stopped.")

