"""
tests/test_gateway_messaging.py — Consolidated Gateway Daemon, Messaging Adapters & Inbox Suite.

Consolidates assertions from:
  - tests/verify_gateway_core.py
  - tests/verify_adapters.py
  - tests/verify_whatsapp_email.py
  - tests/test_inbox_summarizer.py
  - tests/test_tier5_adversarial_hardening.py (Suite 3: WhatsApp bridge adversarial & pairing)
  - tests/test_e2e_efficiency.py (Tier 4 WhatsApp multi-chunk delivery)
  + regression tests for makima/tools/messaging/whatsapp.py (send_whatsapp_message & check_whatsapp_status).
"""

from __future__ import annotations

import asyncio
import email.utils
import time
from datetime import datetime, timedelta, timezone
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from makima.core.engine import EngineResult
from makima.core.http_pool import close_shared_client, get_shared_client
from makima.gateway import (
    GatewayDaemon,
    GatewayScheduler,
    GatewaySecurityManager,
)
from makima.gateway.adapters import (
    BaseAdapter,
    DiscordAdapter,
    EmailAdapter,
    TelegramAdapter,
    WhatsAppAdapter,
    normalize_whatsapp_jid,
    parse_email_message,
    split_message,
)
from makima.gateway.inbox import (
    InboxManager,
    InboxMessage,
    InboxStore,
    PriorityClassifier,
    PriorityLevel,
    reset_inbox_manager,
)
from makima.tools.messaging.inbox import (
    configure_vip_contacts,
    get_inbox_messages,
    mark_inbox_messages_read,
    summarize_inbox,
)
from makima.tools.messaging.whatsapp import (
    check_whatsapp_status,
    send_whatsapp_message,
)


# ---------------------------------------------------------------------------
# Shared Helpers & Fixtures
# ---------------------------------------------------------------------------


class _MockEngine:
    """Mock HermesAgentEngine that records calls and returns deterministic results."""

    def __init__(self, reply_content: str = "Mocked engine response from Makima") -> None:
        self.reply_content = reply_content
        self.call_history: List[Dict[str, Any]] = []

    async def run(self, prompt: str = "", **kwargs: Any) -> EngineResult:
        self.call_history.append({"prompt": prompt, "kwargs": kwargs})
        return EngineResult(
            content=self.reply_content,
            messages=[],
            turn_count=1,
            tool_calls_executed=0,
            completed=True,
            model_used="mock-model",
        )


def _make_telegram_mock(user_id: int, text: str, first_name: str = "Alice", is_command: bool = False):
    update = MagicMock()
    update.effective_user.id = user_id
    update.effective_user.first_name = first_name
    update.effective_chat.id = 99887766
    update.effective_message.text = text
    update.effective_message.caption = None
    update.message = update.effective_message

    context = MagicMock()
    context.bot = MagicMock()
    context.bot.send_message = AsyncMock()
    context.bot.send_chat_action = AsyncMock()
    context.bot.send_document = AsyncMock()
    context.args = text.split()[1:] if (is_command and text.startswith("/")) else []
    return update, context


def _make_discord_mock(
    author_id: int,
    content: str,
    is_bot: bool = False,
    is_dm: bool = False,
    is_mentioned: bool = False,
    bot_id: int = 999999,
):
    import discord

    message = MagicMock()
    message.author.id = author_id
    message.author.bot = is_bot
    message.author.display_name = f"User_{author_id}"
    message.content = content
    message.reply = AsyncMock()

    message.channel = MagicMock(spec=discord.DMChannel) if is_dm else MagicMock()
    message.channel.send = AsyncMock()
    typing_cm = MagicMock()
    typing_cm.__aenter__ = AsyncMock()
    typing_cm.__aexit__ = AsyncMock()
    message.channel.typing.return_value = typing_cm

    bot_user = MagicMock()
    bot_user.id = bot_id
    message.mentions = [bot_user] if is_mentioned else []
    return message, bot_user


def _build_raw_email(
    from_addr: str,
    to_addr: str,
    subject: str,
    body: str,
    message_id: Optional[str] = None,
    is_multipart: bool = False,
) -> bytes:
    if is_multipart:
        msg = MIMEMultipart()
        msg["From"] = from_addr
        msg["To"] = to_addr
        msg["Subject"] = subject
        msg["Message-ID"] = message_id or email.utils.make_msgid()
        msg.attach(MIMEText(body, "plain", "utf-8"))
        attachment = MIMEApplication(b"dummy data", Name="dummy.txt")
        attachment["Content-Disposition"] = 'attachment; filename="dummy.txt"'
        msg.attach(attachment)
        return msg.as_bytes()
    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg["Message-ID"] = message_id or email.utils.make_msgid()
    return msg.as_bytes()


@pytest.fixture
def temp_inbox_store(tmp_path: Path) -> InboxStore:
    return InboxStore(db_path=tmp_path / "test_inbox.sqlite3")


@pytest.fixture
def temp_inbox_manager(temp_inbox_store: InboxStore):
    reset_inbox_manager()
    manager = InboxManager(store=temp_inbox_store, classifier=PriorityClassifier())
    yield manager
    reset_inbox_manager()


# ---------------------------------------------------------------------------
# 1. Gateway Core: Security Manager, Scheduler, Daemon (verify_gateway_core.py)
# ---------------------------------------------------------------------------


def test_security_allowlist_and_rejection(tmp_path: Path) -> None:
    storage_file = tmp_path / "auth.json"
    sec = GatewaySecurityManager(
        allow_all_users=False,
        allowlist_user_ids=["user_admin", "123456789"],
        pairing_code_enabled=False,
        storage_path=storage_file,
    )
    assert sec.is_user_authorized("telegram", "user_admin") is True
    assert sec.is_user_authorized("discord", "123456789") is True
    assert sec.is_user_authorized("telegram", "unknown_hacker") is False
    assert sec.is_user_authorized("discord", "999999999") is False

    sec_open = GatewaySecurityManager(allow_all_users=True, allowlist_user_ids=[], storage_path=storage_file)
    assert sec_open.is_user_authorized("telegram", "anyone") is True

    sec_wildcard = GatewaySecurityManager(allow_all_users=False, allowlist_user_ids=["*"], storage_path=storage_file)
    assert sec_wildcard.is_user_authorized("whatsapp", "+1234567890") is True


def test_security_pairing_system_and_persistence(tmp_path: Path) -> None:
    storage_file = tmp_path / "paired_users.json"
    sec = GatewaySecurityManager(
        allow_all_users=False,
        allowlist_user_ids=[],
        pairing_code_enabled=True,
        storage_path=storage_file,
        ttl_seconds=60,
    )
    assert sec.is_user_authorized("telegram", "alice_tg") is False

    code = sec.generate_pairing_code()
    assert code.startswith("MK-") and len(code) == 7
    assert sec.get_active_pairing_code() == code

    assert sec.verify_pairing_code("telegram", "alice_tg", "MK-WRONG") is False
    assert sec.is_user_authorized("telegram", "alice_tg") is False

    assert sec.verify_pairing_code("telegram", "alice_tg", code) is True
    assert sec.is_user_authorized("telegram", "alice_tg") is True
    assert sec.get_active_pairing_code() is None
    assert sec.verify_pairing_code("discord", "bob_dc", code) is False

    sec_reloaded = GatewaySecurityManager(allow_all_users=False, allowlist_user_ids=[], storage_path=storage_file)
    assert sec_reloaded.is_user_authorized("telegram", "alice_tg") is True
    assert sec_reloaded.revoke_user("telegram", "alice_tg") is True
    assert sec_reloaded.is_user_authorized("telegram", "alice_tg") is False

    sec_expired = GatewaySecurityManager(
        allow_all_users=False, allowlist_user_ids=[], storage_path=storage_file, ttl_seconds=-1
    )
    exp_code = sec_expired.generate_pairing_code()
    assert sec_expired.verify_pairing_code("telegram", "charlie", exp_code) is False


@pytest.mark.asyncio
async def test_gateway_scheduler_reminders_and_cron() -> None:
    scheduler = GatewayScheduler(timezone_str="UTC")
    scheduler.start()
    assert scheduler.is_running is True
    try:
        reminder_fired = asyncio.Event()
        received_messages: List[str] = []

        async def reminder_callback(msg: str) -> None:
            received_messages.append(msg)
            reminder_fired.set()

        target_iso = (datetime.now(timezone.utc) + timedelta(seconds=0.3)).isoformat()
        job = scheduler.schedule_reminder(
            job_id="test_rem_001",
            run_at_iso=target_iso,
            message="Meeting with engineering lead",
            callback=reminder_callback,
        )
        assert job is not None and job.id == "test_rem_001"

        await asyncio.wait_for(reminder_fired.wait(), timeout=2.0)
        assert received_messages == ["Meeting with engineering lead"]

        cron_job = scheduler.schedule_cron(
            job_id="test_cron_hourly",
            cron_expr="0 * * * *",
            callback=lambda: None,
        )
        assert cron_job.id == "test_cron_hourly"
        assert "test_cron_hourly" in [j["id"] for j in scheduler.list_jobs()]
        assert scheduler.cancel_job("test_cron_hourly") is True
        assert "test_cron_hourly" not in [j["id"] for j in scheduler.list_jobs()]
    finally:
        scheduler.shutdown(wait=False)
        assert scheduler.is_running is False


@pytest.mark.asyncio
async def test_gateway_daemon_lifecycle(tmp_path: Path) -> None:
    sec = GatewaySecurityManager(
        allow_all_users=False,
        allowlist_user_ids=["admin"],
        storage_path=tmp_path / "daemon_auth.json",
    )
    daemon = GatewayDaemon(security_manager=sec, scheduler=GatewayScheduler())

    class MockPlatformAdapter:
        def __init__(self, name: str) -> None:
            self.name = name
            self.started = False
            self.stopped = False

        async def start(self) -> None:
            self.started = True

        async def stop(self) -> None:
            self.stopped = True

    tg_adapter = MockPlatformAdapter("telegram")
    dc_adapter = MockPlatformAdapter("discord")
    daemon.register_adapter("telegram", tg_adapter)
    daemon.register_adapter("discord", dc_adapter)
    assert len(daemon.adapters) == 2
    assert daemon.get_adapter("telegram") is tg_adapter

    await daemon.start()
    assert daemon.is_running is True and daemon.scheduler.is_running is True
    assert tg_adapter.started is True and dc_adapter.started is True

    await daemon.stop()
    assert daemon.is_running is False and daemon.scheduler.is_running is False
    assert tg_adapter.stopped is True and dc_adapter.stopped is True


# ---------------------------------------------------------------------------
# 2. Telegram & Discord Adapters (verify_adapters.py)
# ---------------------------------------------------------------------------


def test_adapter_interface_conformance_and_chunking() -> None:
    with pytest.raises(TypeError):
        BaseAdapter()  # type: ignore[abstract]

    short = "Hello, world!"
    assert split_message(short, max_length=100) == [short]

    long_text = ("First paragraph.\n\n" * 50) + "Final sentence."
    chunks = split_message(long_text, max_length=200)
    assert len(chunks) > 1
    assert all(len(c) <= 200 for c in chunks)
    assert "First paragraph." in chunks[0] and "Final sentence." in chunks[-1]

    tg = TelegramAdapter(token="mock:token")
    assert tg.name == "telegram" and tg.platform_name == "Telegram" and tg.is_connected is False

    dc = DiscordAdapter(token="mock.token")
    assert dc.name == "discord" and dc.platform_name == "Discord" and dc.is_connected is False


@pytest.mark.asyncio
async def test_telegram_adapter_flow_and_outbound(tmp_path: Path) -> None:
    sec_mgr = GatewaySecurityManager(
        allow_all_users=False,
        allowlist_user_ids=[],
        pairing_code_enabled=True,
        storage_path=tmp_path / "tg_users.json",
    )
    engine = _MockEngine(reply_content="Autonomous response from Makima for Telegram!")
    adapter = TelegramAdapter(token="123456:ABC-DEF", security_manager=sec_mgr, engine=engine)
    uid = 111111

    up_start, ctx_start = _make_telegram_mock(uid, "/start", is_command=True)
    await adapter.handle_start_command(up_start, ctx_start)
    start_reply = ctx_start.bot.send_message.call_args[1]["text"]
    assert "Authorization Required" in start_reply and "/pair <CODE>" in start_reply

    up_msg, ctx_msg = _make_telegram_mock(uid, "What can you do?")
    await adapter.handle_text_message(up_msg, ctx_msg)
    assert "Access Denied" in ctx_msg.bot.send_message.call_args[1]["text"]
    assert len(engine.call_history) == 0

    up_fail, ctx_fail = _make_telegram_mock(uid, "/pair INVALID", is_command=True)
    await adapter.handle_pair_command(up_fail, ctx_fail)
    assert "Pairing Failed" in ctx_fail.bot.send_message.call_args[1]["text"]
    assert not sec_mgr.is_user_authorized("telegram", str(uid))

    code = sec_mgr.generate_pairing_code()
    up_ok, ctx_ok = _make_telegram_mock(uid, f"/pair {code}", is_command=True)
    await adapter.handle_pair_command(up_ok, ctx_ok)
    assert "Pairing Successful" in ctx_ok.bot.send_message.call_args[1]["text"]
    assert sec_mgr.is_user_authorized("telegram", str(uid))

    up_auth, ctx_auth = _make_telegram_mock(uid, "Summarize system status")
    await adapter.handle_text_message(up_auth, ctx_auth)
    assert len(engine.call_history) == 1 and engine.call_history[0]["prompt"] == "Summarize system status"
    assert "Autonomous response from Makima for Telegram!" in ctx_auth.bot.send_message.call_args[1]["text"]

    up_s2, ctx_s2 = _make_telegram_mock(uid, "/start", is_command=True)
    await adapter.handle_start_command(up_s2, ctx_s2)
    assert "You are authorized" in ctx_s2.bot.send_message.call_args[1]["text"]

    # Outbound API & file dispatch
    out_tg = TelegramAdapter(token="mock:token")
    mock_app = MagicMock()
    mock_app.bot.send_message = AsyncMock(return_value="sent_msg")
    mock_app.bot.send_document = AsyncMock(return_value="sent_doc")
    out_tg._app = mock_app

    assert len(await out_tg.send_message(12345, "Hello Telegram outbound!")) == 1
    assert mock_app.bot.send_message.called
    with pytest.raises(FileNotFoundError):
        await out_tg.send_file(12345, tmp_path / "nonexistent_file.pdf")

    sample_file = tmp_path / "invoice.txt"
    sample_file.write_text("Test file content", encoding="utf-8")
    await out_tg.send_file(12345, sample_file, caption="Invoice")
    assert mock_app.bot.send_document.called


@pytest.mark.asyncio
async def test_discord_adapter_flow(tmp_path: Path) -> None:
    sec_mgr = GatewaySecurityManager(
        allow_all_users=False,
        allowlist_user_ids=[],
        pairing_code_enabled=True,
        storage_path=tmp_path / "dc_users.json",
    )
    engine = _MockEngine(reply_content="Autonomous response from Makima for Discord!")
    adapter = DiscordAdapter(token="MTA5ODc2NTQzMjEwOTg3NjU0Mw.GhIjKl", security_manager=sec_mgr, engine=engine)
    client = adapter.build_client()
    bot_user = MagicMock()
    bot_user.id = 999999
    client._connection.user = bot_user

    dc_uid = 222222
    msg_bot, _ = _make_discord_mock(999999, "Self message", is_bot=True)
    await adapter.handle_message(msg_bot)
    assert not msg_bot.reply.called

    msg_nomention, _ = _make_discord_mock(dc_uid, "Just talking in channel", is_mentioned=False)
    await adapter.handle_message(msg_nomention)
    assert not msg_nomention.reply.called

    msg_unauth, _ = _make_discord_mock(dc_uid, f"<@{bot_user.id}> Hello bot", is_mentioned=True, bot_id=bot_user.id)
    await adapter.handle_message(msg_unauth)
    assert "Authorization Required" in msg_unauth.reply.call_args[0][0]
    assert "!pair <CODE>" in msg_unauth.reply.call_args[0][0]
    assert len(engine.call_history) == 0

    pair_code = sec_mgr.generate_pairing_code()
    msg_pair, _ = _make_discord_mock(dc_uid, f"!pair {pair_code}")
    await adapter.handle_message(msg_pair)
    assert "Pairing Successful" in msg_pair.reply.call_args[0][0]
    assert sec_mgr.is_user_authorized("discord", str(dc_uid))

    msg_auth, _ = _make_discord_mock(
        dc_uid, f"<@{bot_user.id}> Analyze the latest performance logs", is_mentioned=True, bot_id=bot_user.id
    )
    await adapter.handle_message(msg_auth)
    assert len(engine.call_history) == 1
    assert engine.call_history[0]["prompt"] == "Analyze the latest performance logs"
    assert "Autonomous response from Makima for Discord!" in msg_auth.reply.call_args[0][0]

    msg_dm, _ = _make_discord_mock(dc_uid, "Help me with git rebase", is_dm=True, is_mentioned=False)
    await adapter.handle_message(msg_dm)
    assert len(engine.call_history) == 2
    assert engine.call_history[1]["prompt"] == "Help me with git rebase"


# ---------------------------------------------------------------------------
# 3. Email & WhatsApp Adapters (verify_whatsapp_email.py + Tier 4/5)
# ---------------------------------------------------------------------------


def test_email_parsing() -> None:
    raw_single = _build_raw_email(
        from_addr="Alice Smith <alice@example.com>",
        to_addr="makima@example.com",
        subject="Project Alpha Status",
        body="Please provide an update on Project Alpha.",
        message_id="<msg-001@example.com>",
        is_multipart=False,
    )
    parsed_single = parse_email_message(raw_single)
    assert parsed_single["from_name"] == "Alice Smith"
    assert parsed_single["from_email"] == "alice@example.com"
    assert parsed_single["subject"] == "Project Alpha Status"
    assert parsed_single["message_id"] == "<msg-001@example.com>"
    assert "Please provide an update" in parsed_single["body"]

    raw_multi = _build_raw_email(
        from_addr="bob@example.com",
        to_addr="makima@example.com",
        subject="Report with attachment",
        body="Here is the report body.",
        is_multipart=True,
    )
    parsed_multi = parse_email_message(raw_multi)
    assert parsed_multi["from_email"] == "bob@example.com"
    assert parsed_multi["body"] == "Here is the report body."


@pytest.mark.asyncio
async def test_email_security_pairing_and_mock_imap_smtp(tmp_path: Path) -> None:
    sec_mgr = GatewaySecurityManager(
        allow_all_users=False,
        allowlist_user_ids=[],
        pairing_code_enabled=True,
        storage_path=tmp_path / "email_users.json",
    )
    engine = _MockEngine(reply_content="Autonomous response for Email.")
    adapter = EmailAdapter(
        username="makima@test.com",
        password="password",
        security_manager=sec_mgr,
        engine=engine,
    )

    sent_emails: List[Dict[str, Any]] = []

    async def mock_send_message(recipient_id, text, subject="Message", in_reply_to=None):
        sent_emails.append({"recipient": recipient_id, "text": text, "subject": subject, "in_reply_to": in_reply_to})

    adapter.send_message = mock_send_message  # type: ignore[method-assign]
    unauth_sender = "stranger@unknown.org"

    res1 = await adapter.handle_incoming_email(
        _build_raw_email(
            f"Stranger <{unauth_sender}>", "makima@test.com", "Can I use your bot?", "Hello", "<req-01@unknown.org>"
        )
    )
    assert res1["status"] == "unauthorized"
    assert "Authorization Required" in sent_emails[0]["text"]
    assert sent_emails[0]["in_reply_to"] == "<req-01@unknown.org>"
    assert len(engine.call_history) == 0

    res2 = await adapter.handle_incoming_email(
        _build_raw_email(unauth_sender, "makima@test.com", "Re: MK-0000", "Here: MK-0000", "<req-02@unknown.org>")
    )
    assert res2["status"] == "pairing_failed" and "Pairing Failed" in sent_emails[1]["text"]

    code = sec_mgr.generate_pairing_code()
    res3 = await adapter.handle_incoming_email(
        _build_raw_email(unauth_sender, "makima@test.com", "Pairing", f"Code: {code}", "<req-03@unknown.org>")
    )
    assert res3["status"] == "paired" and "Pairing Successful" in sent_emails[2]["text"]
    assert sec_mgr.is_allowed(unauth_sender)

    res4 = await adapter.handle_incoming_email(
        _build_raw_email(
            unauth_sender,
            "makima@test.com",
            "Quarterly Analysis",
            "Please prepare the quarterly performance review.",
            "<task-01@unknown.org>",
        )
    )
    assert res4["status"] == "success"
    assert len(engine.call_history) == 1 and "quarterly performance review" in engine.call_history[0]["prompt"]
    assert sent_emails[3]["in_reply_to"] == "<task-01@unknown.org>"
    assert sent_emails[3]["subject"] == "Re: Quarterly Analysis"

    # Mock IMAP polling & SMTP attachments
    sample_email = _build_raw_email(
        "reporter@daily.com", "makima@test.com", "Automated Report Query", "Run system diagnostics now.", "<diag-99@daily.com>"
    )
    mock_imap = MagicMock()
    mock_imap.select.return_value = ("OK", [b"1"])
    mock_imap.search.return_value = ("OK", [b"101"])
    mock_imap.fetch.return_value = ("OK", [(b"101 (RFC822 {100}", sample_email), b")"])
    mock_smtp = MagicMock()
    mock_smtp.send_message = MagicMock()

    imap_adapter = EmailAdapter(
        username="makima@test.com",
        password="password",
        security_manager=GatewaySecurityManager(allow_all_users=True, storage_path=tmp_path / "imap_users.json"),
        engine=_MockEngine(reply_content="Processed via IMAP poll!"),
        imap_factory=lambda: mock_imap,
        smtp_factory=lambda: mock_smtp,
    )
    poll_res = await imap_adapter.check_unseen_emails()
    assert len(poll_res) == 1 and poll_res[0]["status"] == "success"
    assert mock_imap.search.called and mock_imap.fetch.called and mock_smtp.send_message.called

    sample_file = tmp_path / "budget.xlsx"
    sample_file.write_bytes(b"PK\x03\x04mock excel bytes")
    sent_msg = await imap_adapter.send_file("cfo@company.com", sample_file, caption="Q1 Budget", subject="Fiscal Plan 2026")
    assert sent_msg["Subject"] == "Fiscal Plan 2026" and sent_msg["To"] == "cfo@company.com"


@pytest.mark.asyncio
async def test_whatsapp_security_pairing_and_bridge_dispatch(tmp_path: Path) -> None:
    assert normalize_whatsapp_jid("+1 (555) 234-5678") == "15552345678"
    assert normalize_whatsapp_jid("447123456789@s.whatsapp.net") == "447123456789"
    assert normalize_whatsapp_jid("919876543210@c.us") == "919876543210"
    assert normalize_whatsapp_jid("  +91-987-654-3210  ") == "919876543210"
    assert normalize_whatsapp_jid("12345") == "12345"

    sec_mgr = GatewaySecurityManager(
        allow_all_users=False,
        allowlist_user_ids=[],
        pairing_code_enabled=True,
        storage_path=tmp_path / "wa_users.json",
    )
    engine = _MockEngine(reply_content="Autonomous response from Makima for WhatsApp!")
    adapter = WhatsAppAdapter(security_manager=sec_mgr, engine=engine)
    phone = "15550001111"

    assert (await adapter.handle_incoming_message({"from": f"{phone}@s.whatsapp.net", "text": "Hello"}))["status"] == "unauthorized"
    assert len(engine.call_history) == 0
    assert (await adapter.handle_incoming_message({"from": phone, "text": "!pair MK-FAIL"}))["status"] == "pairing_failed"

    code = sec_mgr.generate_pairing_code()
    assert (await adapter.handle_incoming_message({"from": phone, "text": f"!pair {code}"}))["status"] == "paired"
    assert sec_mgr.is_user_authorized("whatsapp", phone)

    res4 = await adapter.handle_incoming_message({"from": phone, "text": "Check deploy status"})
    assert res4["status"] == "success" and "Autonomous response from Makima for WhatsApp!" in res4["response"]

    # Mock HTTP bridge dispatch + multi-chunk reuse (F2.4 / Tier 4)
    mock_http_client = MagicMock(spec=httpx.AsyncClient)
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"id": "wamid.001", "status": "sent"}
    mock_http_client.post = AsyncMock(return_value=mock_resp)

    bridge_adapter = WhatsAppAdapter(
        bridge_url="http://localhost:3000",
        api_key="secret-bridge-key",
        http_client=mock_http_client,
    )
    send_res = await bridge_adapter.send_message("+1 (555) 888-9999", "Automated alert: High CPU.")
    assert send_res["status"] == "sent" and send_res["recipient"] == "15558889999"
    sent_json = mock_http_client.post.call_args[1]["json"]
    assert mock_http_client.post.call_args[0][0] == "http://localhost:3000/send-message"
    assert sent_json["to"] == "15558889999@s.whatsapp.net"

    mock_http_client.post.reset_mock()
    payload_text = "Executive summary:\n" + ("Bullet point analysis item.\n" * 250)
    chunk_res = await bridge_adapter.send_message("9876543210", payload_text)
    assert chunk_res["status"] == "sent" and chunk_res["chunks_count"] == 2
    assert mock_http_client.post.call_count == 2

    doc_path = tmp_path / "audit.pdf"
    doc_path.write_bytes(b"%PDF-1.4 mock pdf content")
    file_res = await bridge_adapter.send_file("15558889999", doc_path, caption="Security Audit")
    assert file_res["status"] == "sent" and file_res["filename"] == "audit.pdf"
    media_call = mock_http_client.post.call_args
    assert media_call[0][0] == "http://localhost:3000/send-media"
    assert media_call[1]["json"]["filename"] == "audit.pdf" and len(media_call[1]["json"]["data"]) > 0


@pytest.mark.asyncio
async def test_whatsapp_adversarial_unmocked_bridge_resilience(tmp_path: Path) -> None:
    await close_shared_client()
    try:
        client = await get_shared_client()
        assert not client.is_closed

        adapter = WhatsAppAdapter(bridge_url="http://127.0.0.1:59997", api_key="test_api_key_secret")
        res = await adapter.send_message("1234567890", "Test message to dead bridge")
        assert res["status"] == "sent" and res["chunks_count"] == 1
        err_text = res["results"][0]["error"].lower()
        assert any(t in err_text for t in ("connection refused", "connect", "actively refused", "cannot connect", "target machine"))

        long_payload = "Header analysis block.\n" + ("Detailed item description line.\n" * 300)
        res_multi = await adapter.send_message("+1 (555) 019-2834", long_payload)
        assert res_multi["chunks_count"] >= 2
        assert all("error" in item for item in res_multi["results"])

        with pytest.raises(FileNotFoundError):
            await adapter.send_file("1234567890", tmp_path / "does_not_exist.pdf")

        real_file = tmp_path / "test_report.txt"
        real_file.write_text("Makima verification report payload.", encoding="utf-8")
        res_file = await adapter.send_file("1234567890", real_file, caption="Daily Report")
        assert res_file["status"] == "error" and "error" in res_file

        # Unauthorized & invalid pairing log check
        sec = GatewaySecurityManager(storage_path=tmp_path / "adv_wa_sec.json")
        local_adapter = WhatsAppAdapter(bridge_url="", security_manager=sec)
        unauth = await local_adapter.handle_incoming_message({"from": "15559998888", "text": "Hello assistant"})
        assert unauth["status"] == "unauthorized"
        assert "Authorization Required" in local_adapter._sent_messages_log[-1]["text"]
        bad_pair = await local_adapter.handle_incoming_message({"from": "15559998888", "text": "!pair MK-9999"})
        assert bad_pair["status"] == "pairing_failed"
        assert "Pairing Failed" in local_adapter._sent_messages_log[-1]["text"]
        assert not (await get_shared_client()).is_closed
    finally:
        await close_shared_client()


def test_whatsapp_tools_offline_and_mocked_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: send_whatsapp_message & check_whatsapp_status handle offline/mocked bridges safely."""
    monkeypatch.delenv("WHATSAPP_BRIDGE_URL", raising=False)
    monkeypatch.delenv("WHATSAPP_API_KEY", raising=False)

    bad_num = send_whatsapp_message("123", "Hi")
    assert bad_num["success"] is False

    empty_msg = send_whatsapp_message("+91 98765 43210", "   ")
    assert empty_msg["success"] is False

    offline_res = send_whatsapp_message("+91 98765 43210", "Hello World", open_desktop_if_offline=False)
    assert offline_res["success"] is True
    assert offline_res["status"] == "bridge_offline_ready"
    assert offline_res["recipient"] == "919876543210"
    assert "whatsapp://send?phone=919876543210" in offline_res["native_uri"]
    assert "https://wa.me/919876543210" in offline_res["web_link"]

    mock_client = MagicMock()
    mock_post_resp = MagicMock(status_code=200, text="ok")
    mock_get_resp = MagicMock(
        status_code=200,
        headers={"content-type": "application/json"},
        json=lambda: {"authenticated": True, "phone": "919876543210"},
    )
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client.post.return_value = mock_post_resp
    mock_client.get.return_value = mock_get_resp

    with patch("makima.tools.messaging.whatsapp.httpx.Client", return_value=mock_client):
        delivered = send_whatsapp_message("919876543210", "Status ping", bridge_url="http://127.0.0.1:3001/")
        assert delivered["success"] is True and delivered["status"] == "delivered_via_bridge"
        status_ok = check_whatsapp_status(bridge_url="http://127.0.0.1:3001")
        assert status_ok["connected"] is True and status_ok["bridge_online"] is True

    # Dead localhost port check
    status_down = check_whatsapp_status(bridge_url="http://127.0.0.1:59997")
    assert status_down["connected"] is False and status_down["bridge_online"] is False


# ---------------------------------------------------------------------------
# 4. Universal Inbox Summarizer & IMAP BODY.PEEK[] (test_inbox_summarizer.py)
# ---------------------------------------------------------------------------


def test_classifier_urgency_outage_vip_otp_finance_marketing_and_speed() -> None:
    classifier = PriorityClassifier(vip_contacts={"+919999988888", "boss@corp.com", "CEO"})

    lvl, reason = classifier.classify("+1234567890", "Alice", "Project update", "Urgent task, deadline is today asap!")
    assert lvl in (PriorityLevel.HIGH, PriorityLevel.CRITICAL) and ("urgent" in reason.lower() or "urgency" in reason.lower())

    lvl_hi, reason_hi = classifier.classify("+919876543210", "Rahul", "", "Bhai jaldi dekh zaroori file bhejo turant")
    assert lvl_hi == PriorityLevel.HIGH and ("jaldi" in reason_hi.lower() or "urgency" in reason_hi.lower())

    lvl_crit, reason_crit = classifier.classify("alerts@ops.io", "DevOps", "P0", "Production server down! Outage detected.")
    assert lvl_crit == PriorityLevel.CRITICAL and "critical" in reason_crit.lower()

    assert classifier.classify("+91 99999 88888", "Unknown", "", "Got a minute?")[0] == PriorityLevel.HIGH
    assert classifier.classify("boss@corp.com", "Boss", "Quick", "Good job")[0] == PriorityLevel.HIGH
    assert classifier.classify("random@gmail.com", "Stranger", "", "Hey what's up?")[0] == PriorityLevel.NORMAL

    lvl_otp, reason_otp = classifier.classify("VK-VERIFY", "Google", "", "482910 is your Google verification code.")
    assert lvl_otp == PriorityLevel.HIGH and "otp" in reason_otp.lower()

    lvl_bank, reason_bank = classifier.classify("HDFCBK", "Bank", "", "Acct ending 4091 debited by INR 4,500.00.")
    assert lvl_bank == PriorityLevel.HIGH and "financial" in reason_bank.lower()

    lvl_promo, reason_promo = classifier.classify("news@store.com", "Deals", "50% off", "Unsubscribe here.")
    assert lvl_promo == PriorityLevel.LOW and "promotional" in reason_promo.lower()

    t0 = time.perf_counter()
    for _ in range(1000):
        classifier.classify("+919876543210", "Colleague", "Urgent update", "Please join asap, server down!")
    assert ((time.perf_counter() - t0) / 1000) * 1000 < 0.5


def test_inbox_store_crud(temp_inbox_store: InboxStore) -> None:
    store = temp_inbox_store
    store.add_message(
        InboxMessage("msg_1", "whatsapp", "+911234567890", "Boss", "", "Send slides urgently", time.time() - 100, False, PriorityLevel.HIGH.value, "Urgency")
    )
    store.add_message(
        InboxMessage("msg_2", "email", "client@acme.com", "Client", "Contract", "Please review proposal.", time.time() - 50, False, PriorityLevel.NORMAL.value)
    )
    store.add_message(
        InboxMessage("msg_3", "telegram", "12345", "Dev Group", "", "Server down!", time.time(), False, PriorityLevel.CRITICAL.value)
    )

    assert len(store.get_messages(platform="all")) == 3
    assert store.get_messages(platform="whatsapp")[0].id == "msg_1"
    assert len(store.get_messages(platform="all", min_importance="high")) == 2
    assert store.get_unread_count() == 3
    store.mark_as_read(message_ids=["msg_1"])
    assert store.get_unread_count() == 2
    store.mark_as_read(platform="telegram")
    assert store.get_unread_count() == 1


def test_inbox_manager_proactive_and_tools(temp_inbox_manager: InboxManager) -> None:
    # Proactive alert dispatch & tool integration
    mgr = temp_inbox_manager
    with patch("makima.tools.os.notifications.show_desktop_notification", return_value={"success": True}) as mock_notify:
        _, notified_norm = mgr.ingest_message("whatsapp", "+1111", "Friend", "Hey kya chal raha hai?", notify=True)
        assert notified_norm is False and mock_notify.call_count == 0

        _, notified_high = mgr.ingest_message("whatsapp", "+2222", "Manager", "URGENT: Client meeting asap", notify=True)
        assert notified_high is True and mock_notify.call_count == 1
        assert "WHATSAPP" in mock_notify.call_args[1]["title"]

    mgr.ingest_message("email", "bank@hdfc.com", "HDFC Bank", subject="Txn Alert", content="Acct debited INR 2,000", notify=False)
    mgr.ingest_message("telegram", "54321", "Mom", content="Dinner ready", notify=False)

    with patch("makima.tools.messaging.inbox.get_inbox_manager", return_value=mgr):
        res_all = summarize_inbox(platform="all", unread_only=True, hours=24)
        assert res_all["success"] is True and res_all["total_count"] == 4 and "Inbox Briefing: ALL" in res_all["summary"]

        res_wa = summarize_inbox(platform="whatsapp", unread_only=True, hours=24)
        assert res_wa["success"] is True and res_wa["total_count"] == 2

        filtered = summarize_inbox(
            platform="whatsapp", unread_only=True, hours=24, limit=1, min_importance="high"
        )
        assert filtered["total_count"] == 1 and len(filtered["messages"]) == 1

        from makima.tools import get_registry
        registry = get_registry(auto_discover=True)
        assert registry.has("summarize_inbox")
        assert not registry.has("get_inbox_messages")

        raw_res = get_inbox_messages(platform="all", unread_only=True, limit=10)
        assert raw_res["success"] is True and raw_res["count"] == 4

        mark_res = mark_inbox_messages_read(platform="all")
        assert mark_res["success"] is True and mark_res["marked_read_count"] == 4 and mark_res["remaining_unread"] == 0

        assert configure_vip_contacts(action="add", contact="+919999900000", notes="CEO")["action"] == "added"
        assert mgr.classifier.is_vip("+919999900000")
        vips = configure_vip_contacts(action="list")["vips"]
        assert any(v["contact"] in ("919999900000", "+919999900000") for v in vips)
        assert configure_vip_contacts(action="remove", contact="+919999900000")["success"] is True
        assert mgr.classifier.is_vip("+919999900000") is False


@pytest.mark.asyncio
async def test_non_destructive_email_fetch(tmp_path: Path) -> None:
    from makima.gateway.adapters.email_daemon import EmailAdapter as DaemonEmailAdapter

    mock_imap = MagicMock()
    mock_imap.select.return_value = ("OK", [b"1"])
    mock_imap.search.return_value = ("OK", [b"101"])
    raw_email_sample = (
        b"From: boss@corp.com\r\nSubject: Urgent Strategy Update\r\n"
        b"Message-ID: <test1234@corp.com>\r\n\r\nPlease review this urgently.\r\n"
    )
    mock_imap.fetch.return_value = ("OK", [(b"101 (BODY.PEEK[] {100})", raw_email_sample)])
    mock_smtp = MagicMock()
    isolated_inbox = InboxManager(store=InboxStore(db_path=tmp_path / "peek_inbox.sqlite3"))

    adapter = DaemonEmailAdapter(
        security_manager=GatewaySecurityManager(allow_all_users=True, storage_path=tmp_path / "peek_sec.json"),
        engine=_MockEngine(reply_content="Email reviewed safely."),
        imap_factory=lambda: mock_imap,
        smtp_factory=lambda: mock_smtp,
    )
    with patch("makima.gateway.inbox.get_inbox_manager", return_value=isolated_inbox), patch(
        "makima.tools.os.notifications.show_desktop_notification", return_value={"success": True}
    ):
        results = await adapter.check_unseen_emails(mark_seen=False)
    assert len(results) >= 1
    assert any("(BODY.PEEK[])" in call[0][1] for call in mock_imap.fetch.call_args_list)
    assert mock_imap.store.call_count == 0
