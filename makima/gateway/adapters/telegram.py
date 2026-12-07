"""
Makima v2 — Multi-Platform Gateway: Telegram Adapter.
Architectural Pattern: python-telegram-bot v20+ Async Application with GatewaySecurityManager integration.
Zero-Hardcoding Guarantee: Token dynamically acquired from environment / settings, pairing security enforced.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple, Union

import telegram
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from makima.config import get_settings
from makima.gateway.adapters.base import BaseAdapter, PendingApproval, split_message

if TYPE_CHECKING:
    from makima.core.engine import HermesAgentEngine
    from makima.gateway.security import GatewaySecurityManager

logger = logging.getLogger("makima.gateway.adapters.telegram")


class TelegramAdapter(BaseAdapter):
    """
    Production-grade Telegram Bot adapter integrating python-telegram-bot Application
    with Makima's GatewaySecurityManager and autonomous HermesAgentEngine.
    """

    MAX_MESSAGE_LENGTH: int = 4000

    def __init__(
        self,
        token: Optional[str] = None,
        security_manager: Optional[GatewaySecurityManager] = None,
        engine: Optional[HermesAgentEngine] = None,
    ):
        super().__init__(security_manager=security_manager, engine=engine)
        self._token = token or self._resolve_token()
        self._app: Optional[Application] = None
        self._approval_prompt_states: Dict[Tuple[str, str], Dict[str, Any]] = {}

    @property
    def name(self) -> str:
        return "telegram"

    @property
    def platform_name(self) -> str:
        return "Telegram"

    @property
    def token(self) -> Optional[str]:
        return self._token

    @property
    def app(self) -> Optional[Application]:
        return self._app

    def _resolve_token(self) -> Optional[str]:
        """Dynamically resolves bot token from configuration or environment."""
        try:
            settings = get_settings()
            token_env = settings.gateway.platforms.telegram.token_env
            return os.getenv(token_env)
        except Exception:
            return os.getenv("TELEGRAM_BOT_TOKEN")

    def build_application(self) -> Application:
        """Constructs and wires the telegram Application instance with all handlers."""
        if not self._token:
            raise ValueError(
                "Cannot build Telegram application: bot token is missing. "
                "Provide token parameter or set TELEGRAM_BOT_TOKEN in environment."
            )

        app = ApplicationBuilder().token(self._token).concurrent_updates(True).build()

        # Wire handlers
        app.add_handler(CommandHandler("start", self.handle_start_command))
        app.add_handler(CommandHandler("pair", self.handle_pair_command))
        app.add_handler(CommandHandler("approve", self.handle_approve_command))
        app.add_handler(CommandHandler("deny", self.handle_deny_command))
        app.add_handler(
            CallbackQueryHandler(
                self.handle_approval_callback,
                pattern=r"^hitl:(allow|deny):[A-Za-z0-9]+$",
            )
        )
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_text_message))
        app.add_handler(MessageHandler(filters.VOICE, self.handle_voice_message))
        app.add_handler(MessageHandler(filters.PHOTO, self.handle_photo_message))

        self._app = app
        return app

    # -----------------------------------------------------------------------
    # Group Mention & Markdown Helpers
    # -----------------------------------------------------------------------

    def _require_mention_in_groups(self) -> bool:
        try:
            settings = get_settings()
            return bool(settings.gateway.platforms.telegram.require_mention_in_groups)
        except Exception:
            return True

    @staticmethod
    def _is_group_chat(update: Update) -> bool:
        chat = getattr(update, "effective_chat", None)
        chat_type = getattr(chat, "type", None) if chat is not None else None
        return isinstance(chat_type, str) and chat_type.lower() in ("group", "supergroup")

    @staticmethod
    def _is_bot_mentioned_or_replied(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str = "") -> bool:
        bot = getattr(context, "bot", None)
        bot_id = getattr(bot, "id", None) if bot is not None else None
        bot_username = getattr(bot, "username", None) if bot is not None else None

        msg = getattr(update, "effective_message", None)
        if msg is not None:
            reply_to = getattr(msg, "reply_to_message", None)
            if reply_to is not None and isinstance(bot_id, int):
                reply_user = getattr(reply_to, "from_user", None)
                if getattr(reply_user, "id", None) == bot_id:
                    return True

        if isinstance(bot_username, str) and bot_username.strip():
            mention_token = f"@{bot_username.strip().lower()}"
            if mention_token in (text or "").lower():
                return True

        return False

    @staticmethod
    def _strip_bot_mention(text: str, context: ContextTypes.DEFAULT_TYPE) -> str:
        bot = getattr(context, "bot", None)
        bot_username = getattr(bot, "username", None) if bot is not None else None
        if isinstance(bot_username, str) and bot_username.strip():
            return re.sub(rf"@{re.escape(bot_username.strip())}\b", "", text, flags=re.IGNORECASE).strip()
        return text

    @staticmethod
    async def _send_markdown_safe(
        bot: Any,
        chat_id: Union[str, int],
        text: str,
    ) -> Any:
        try:
            return await bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=telegram.constants.ParseMode.MARKDOWN,
            )
        except Exception:
            return await bot.send_message(chat_id=chat_id, text=text)

    # -----------------------------------------------------------------------
    # Handler Implementations (Public for direct testability & wire invocation)
    # -----------------------------------------------------------------------

    async def handle_start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handles /start command: greets user and explains pairing if unauthorized."""
        if not update.effective_user or not update.effective_chat:
            return

        user_id = str(update.effective_user.id)
        chat_id = update.effective_chat.id

        if self.security_manager.is_user_authorized("telegram", user_id):
            welcome_text = (
                f"👋 Hello {update.effective_user.first_name or 'there'}!\n\n"
                "I am **NEURIX AI**, your autonomous AI desktop companion.\n"
                "You are authorized. Send me any request or question to begin!"
            )
        else:
            welcome_text = (
                f"👋 Welcome to **NEURIX AI**, {update.effective_user.first_name or 'there'}!\n\n"
                "🔒 **Authorization Required**\n"
                "This NEURIX AI instance is private. To connect your account:\n"
                "1. Ask the host to generate a pairing code from the NEURIX AI console.\n"
                "2. Reply here with: `/pair <CODE>` (e.g. `/pair MK-4821`)\n\n"
                f"Your Telegram ID: `{user_id}`"
            )

        await self._send_markdown_safe(context.bot, chat_id, welcome_text)

    async def handle_pair_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handles /pair <code> command: validates pairing code against security manager."""
        if not update.effective_user or not update.effective_chat:
            return

        user_id = str(update.effective_user.id)
        chat_id = update.effective_chat.id

        # Check if already paired
        if self.security_manager.is_user_authorized("telegram", user_id):
            await context.bot.send_message(
                chat_id=chat_id,
                text="ℹ️ You are already paired and authorized to interact with NEURIX AI.",
            )
            return

        # Check for provided pairing code
        args = context.args or []
        if not args:
            await context.bot.send_message(
                chat_id=chat_id,
                text="⚠️ Please specify your pairing code:\nUsage: `/pair <CODE>`\nExample: `/pair MK-8291`",
                parse_mode=telegram.constants.ParseMode.MARKDOWN,
            )
            return

        submitted_code = args[0].strip()
        is_valid = self.security_manager.verify_pairing_code("telegram", user_id, submitted_code)

        if is_valid:
            await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    "✅ **Pairing Successful!**\n\n"
                    "Your Telegram account has been permanently authorized.\n"
                    "How can NEURIX AI assist you today?"
                ),
                parse_mode=telegram.constants.ParseMode.MARKDOWN,
            )
        else:
            await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    "❌ **Pairing Failed**\n\n"
                    "The provided pairing code is invalid, already consumed, or expired.\n"
                    "Please generate a fresh code on the NEURIX AI host console."
                ),
            )

    def _build_approval_handler(
        self,
        *,
        bot: Any,
        chat_id: Union[str, int],
        requester_id: Union[str, int],
    ) -> Callable[..., Any]:
        """Builds a plain-text + InlineKeyboardMarkup HITL approval handler for Telegram."""
        chat_key = str(chat_id).strip()
        prompt_state: Dict[str, Any] = {"message_id": None, "ui_resolved": False}

        async def _send_prompt(
            pending: PendingApproval,
            tool_args: Dict[str, Any],
            risk_info: Dict[str, Any],
        ) -> None:
            self._approval_prompt_states[(chat_key, pending.nonce)] = prompt_state
            allow_data = f"hitl:allow:{pending.nonce}"
            deny_data = f"hitl:deny:{pending.nonce}"
            keyboard = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("✅ Approve", callback_data=allow_data),
                        InlineKeyboardButton("❌ Deny", callback_data=deny_data),
                    ]
                ]
            )
            preview = self.format_approval_preview(
                pending.tool_name, tool_args, risk_info, max_chars=600
            )
            risk_level = str(
                (risk_info or {}).get("risk_level") or (risk_info or {}).get("level") or "high"
            ).upper()
            reason = str((risk_info or {}).get("reason") or "Interactive approval required.")
            prompt_text = (
                f"🔐 Approval Required ({pending.nonce})\n"
                f"Tool: {pending.tool_name}\n"
                f"Risk: {risk_level} — {reason}\n"
                f"Args: {preview}\n\n"
                f"Tap a button below or reply:\n"
                f"/approve {pending.nonce}  |  /deny {pending.nonce}\n"
                f"(Expires in {int(round(self.approval_timeout_seconds))}s)"
            )
            if len(prompt_text) > self.MAX_MESSAGE_LENGTH:
                prompt_text = prompt_text[: self.MAX_MESSAGE_LENGTH - 3] + "..."

            sent = await bot.send_message(
                chat_id=chat_id,
                text=prompt_text,
                reply_markup=keyboard,
            )
            prompt_state["message_id"] = getattr(sent, "message_id", None)

        async def _on_resolve(pending: PendingApproval, approved: Optional[bool]) -> None:
            self._approval_prompt_states.pop((chat_key, pending.nonce), None)
            msg_id = prompt_state.get("message_id")
            if msg_id is None or prompt_state.get("ui_resolved"):
                return
            prompt_state["ui_resolved"] = True
            try:
                await bot.edit_message_reply_markup(
                    chat_id=chat_id,
                    message_id=msg_id,
                    reply_markup=None,
                )
            except Exception as exc:
                logger.debug("Telegram approval keyboard cleanup skipped: %s", exc)
            del approved

        return self.build_approval_handler(
            chat_id=chat_id,
            requester_id=requester_id,
            send_prompt=_send_prompt,
            on_resolve=_on_resolve,
        )

    async def handle_approval_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handles inline keyboard [Approve] / [Deny] callbacks for HITL tool approvals."""
        del context
        query = getattr(update, "callback_query", None)
        if not query or not getattr(query, "from_user", None) or not getattr(update, "effective_chat", None):
            if query:
                try:
                    await query.answer("Unable to verify chat context.", show_alert=True)
                except Exception:
                    pass
            return

        user_id = str(query.from_user.id)
        chat_id = update.effective_chat.id

        if not self.security_manager.is_user_authorized("telegram", user_id):
            await query.answer("🔒 Access denied.", show_alert=True)
            return

        data = str(getattr(query, "data", "") or "")
        match = re.match(r"^hitl:(allow|deny):([A-Za-z0-9]+)$", data)
        if not match:
            await query.answer("Invalid approval action.", show_alert=True)
            return

        action = match.group(1).lower()
        code = match.group(2).upper()
        approved = action == "allow"

        res = self._approval_coordinator.resolve(
            platform="telegram",
            chat_id=chat_id,
            nonce=code,
            actor_id=user_id,
            approved=approved,
        )

        if res.status in ("approved", "denied"):
            state = self._approval_prompt_states.get((str(chat_id).strip(), code))
            if state is not None:
                state["ui_resolved"] = True
            label = "✅ Approved" if res.status == "approved" else "❌ Denied"
            try:
                await query.answer(f"{label}.")
            except Exception:
                pass
            actor_name = getattr(query.from_user, "first_name", None) or user_id
            try:
                await query.edit_message_text(
                    text=f"{label} ({code}) by {actor_name}.",
                    reply_markup=None,
                )
            except Exception:
                try:
                    await query.edit_message_reply_markup(reply_markup=None)
                except Exception:
                    pass
            return

        if res.status == "forbidden":
            await query.answer(
                "⛔ Only the original requester can approve or deny this action.",
                show_alert=True,
            )
            return

        await query.answer("⚠️ Approval request expired or already resolved.", show_alert=True)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass

    async def _handle_approval_command(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        *,
        approved: bool,
    ) -> None:
        if not update.effective_user or not update.effective_chat:
            return

        user_id = str(update.effective_user.id)
        chat_id = update.effective_chat.id

        if not self.security_manager.is_user_authorized("telegram", user_id):
            await context.bot.send_message(
                chat_id=chat_id,
                text="🔒 Access denied. Authenticate using `/pair <CODE>`.",
                parse_mode=telegram.constants.ParseMode.MARKDOWN,
            )
            return

        args = context.args or []
        verb = "/approve" if approved else "/deny"
        if not args or not str(args[0]).strip():
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"Usage: {verb} <CODE>",
            )
            return

        code = str(args[0]).strip().upper()
        res = self._approval_coordinator.resolve(
            platform="telegram",
            chat_id=chat_id,
            nonce=code,
            actor_id=user_id,
            approved=approved,
        )

        if res.status == "approved":
            await context.bot.send_message(chat_id=chat_id, text=f"✅ Approved action ({code}).")
        elif res.status == "denied":
            await context.bot.send_message(chat_id=chat_id, text=f"❌ Denied action ({code}).")
        elif res.status == "forbidden":
            await context.bot.send_message(
                chat_id=chat_id,
                text="⛔ Only the original requester can approve or deny this action.",
            )
        else:
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"⚠️ Approval request '{code}' expired or was not found.",
            )

    async def handle_approve_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handles /approve <CODE> command for HITL tool approval."""
        await self._handle_approval_command(update, context, approved=True)

    async def handle_deny_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handles /deny <CODE> command for HITL tool denial."""
        await self._handle_approval_command(update, context, approved=False)

    async def handle_text_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handles incoming text messages from users."""
        if not update.effective_user or not update.effective_message or not update.effective_chat:
            return

        user_id = str(update.effective_user.id)
        chat_id = update.effective_chat.id
        raw_text = update.effective_message.text or ""

        if self._is_group_chat(update) and self._require_mention_in_groups():
            if not self._is_bot_mentioned_or_replied(update, context, raw_text):
                return
            raw_text = self._strip_bot_mention(raw_text, context) or raw_text

        # Ingest into InboxManager for zero-cost priority classification & unified storage
        try:
            from makima.gateway.inbox import get_inbox_manager
            get_inbox_manager().ingest_message(
                platform="telegram",
                sender_id=user_id,
                sender_name=update.effective_user.first_name or user_id,
                content=raw_text,
                metadata={
                    "chat_id": chat_id,
                    "username": update.effective_user.username if isinstance(getattr(update.effective_user, "username", None), str) else "",
                },
            )
        except Exception as exc:
            logger.debug(f"Failed to ingest Telegram message into InboxManager: {exc}")

        # Enforce Gateway Security
        if not self.security_manager.is_user_authorized("telegram", user_id):
            await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    "🔒 **Access Denied**\n\n"
                    "You are not authorized to use this NEURIX AI instance.\n"
                    "Authenticate using `/pair <CODE>`."
                ),
                parse_mode=telegram.constants.ParseMode.MARKDOWN,
            )
            return

        if not raw_text.strip():
            return

        # Send typing status
        try:
            await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
        except Exception as e:
            logger.debug(f"Failed to send typing indicator: {e}")

        # Process query through HermesAgentEngine with request-scoped HITL approval handler
        approval_handler = self._build_approval_handler(
            bot=context.bot,
            chat_id=chat_id,
            requester_id=user_id,
        )
        response_text = await self.process_user_query(
            user_id=user_id,
            query=raw_text,
            user_display_name=update.effective_user.first_name,
            approval_handler=approval_handler,
        )

        # Split into compliant chunks
        chunks = split_message(response_text, max_length=self.MAX_MESSAGE_LENGTH)
        for chunk in chunks:
            await context.bot.send_message(
                chat_id=chat_id,
                text=chunk,
            )

    async def handle_voice_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handles incoming voice notes and audio memos."""
        if not update.effective_user or not update.effective_message or not update.effective_chat:
            return

        user_id = str(update.effective_user.id)
        chat_id = update.effective_chat.id

        if self._is_group_chat(update) and self._require_mention_in_groups():
            if not self._is_bot_mentioned_or_replied(update, context):
                return

        if not self.security_manager.is_user_authorized("telegram", user_id):
            await context.bot.send_message(
                chat_id=chat_id,
                text="🔒 Voice memo rejected: You are not authorized. Use `/pair <CODE>`.",
                parse_mode=telegram.constants.ParseMode.MARKDOWN,
            )
            return

        await context.bot.send_message(
            chat_id=chat_id,
            text="🎙️ Voice memo received. Speech processing is queued.",
        )

    async def handle_photo_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handles incoming image uploads."""
        if not update.effective_user or not update.effective_message or not update.effective_chat:
            return

        user_id = str(update.effective_user.id)
        chat_id = update.effective_chat.id
        caption_text = update.effective_message.caption or ""

        if self._is_group_chat(update) and self._require_mention_in_groups():
            if not self._is_bot_mentioned_or_replied(update, context, caption_text):
                return

        if not self.security_manager.is_user_authorized("telegram", user_id):
            await context.bot.send_message(
                chat_id=chat_id,
                text="🔒 Photo rejected: You are not authorized. Use `/pair <CODE>`.",
                parse_mode=telegram.constants.ParseMode.MARKDOWN,
            )
            return

        caption = self._strip_bot_mention(caption_text, context) or "Analyze this image."
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"📷 Image received: '{caption}'. Vision analysis is being processed.",
        )

    # -----------------------------------------------------------------------
    # Outbound Messaging API
    # -----------------------------------------------------------------------

    async def send_message(self, recipient_id: Union[str, int], text: str) -> List[Any]:
        """Transmits text message chunks to target chat ID."""
        if not self._app:
            self.build_application()

        chunks = split_message(text, max_length=self.MAX_MESSAGE_LENGTH)
        sent_messages = []
        for chunk in chunks:
            msg = await self._app.bot.send_message(chat_id=recipient_id, text=chunk)
            sent_messages.append(msg)
        return sent_messages

    async def send_file(
        self,
        recipient_id: Union[str, int],
        file_path: Union[str, Path],
        caption: Optional[str] = None,
    ) -> Any:
        """Transmits document or binary file to target chat ID."""
        if not self._app:
            self.build_application()

        p = Path(file_path).resolve()
        if not p.is_file():
            raise FileNotFoundError(f"File to send does not exist: {file_path}")

        with open(p, "rb") as f:
            return await self._app.bot.send_document(
                chat_id=recipient_id,
                document=f,
                filename=p.name,
                caption=caption,
            )

    # -----------------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------------

    async def start(self) -> None:
        """Initializes application and begins polling for updates."""
        if self._is_connected:
            return

        if not self._app:
            self.build_application()

        logger.info("Starting Telegram adapter polling...")
        await self._app.initialize()
        await self._app.start()
        if self._app.updater:
            await self._app.updater.start_polling()
        self._is_connected = True
        logger.info("Telegram adapter started successfully.")

    async def stop(self) -> None:
        """Gracefully shuts down pending approvals, polling, bot application, and background tasks."""
        logger.info("Stopping Telegram adapter...")
        self._approval_coordinator.cancel_all(platform="telegram")
        try:
            if self._app is not None:
                if getattr(self._app, "updater", None) and self._app.updater.running:
                    await self._app.updater.stop()
                if getattr(self._app, "running", False):
                    await self._app.stop()
                await self._app.shutdown()
        finally:
            await self.drain_background_tasks()
            self._approval_prompt_states.clear()
            self._is_connected = False
        logger.info("Telegram adapter stopped.")

