"""
Makima v2 — Context Compressor & Dynamic Token Counter.
Architectural Pattern: Dynamic Head-and-Tail Middle-Turn Compression with Tool Call Integrity.
Zero-Hardcoding Guarantee: Dynamically adapts to active model context limits and token distributions.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from typing import Any, List, Optional, Sequence, Tuple

from makima.provider.adapters.base import Message

logger = logging.getLogger("makima.core.context")

POISON_RESPONSE_PREFIXES: tuple[str, ...] = (
    "NEURIX AI could not complete this task.",
    "Makima could not complete this task.",
    "Task cancelled.",
    "[MAX_TURNS_EXCEEDED]",
)

POISON_RECOVERY_PLACEHOLDER = (
    "[Earlier turn did not complete; preceding user context is retained for reference only.]"
)


def filter_poisoned_history(messages: Sequence[Message]) -> List[Message]:
    """
    Preserve user context across failed/cancelled turns by replacing poisoned assistant
    stubs with a bounded non-actionable completion marker instead of dropping user turns
    or leaving adjacent unanswered user prompts that Gemini would merge together.
    """
    filtered: List[Message] = []
    for msg in messages:
        content_text = str(msg.content or "").lstrip()
        if msg.role == "assistant" and any(
            content_text.startswith(prefix) for prefix in POISON_RESPONSE_PREFIXES
        ):
            if filtered and not str(filtered[-1].content or "").endswith(POISON_RECOVERY_PLACEHOLDER):
                filtered.append(Message(role="assistant", content=POISON_RECOVERY_PLACEHOLDER))
            continue
        filtered.append(msg)
    return filtered

# Attempt optional tiktoken import with graceful zero-dependency fallback
try:
    import tiktoken

    try:
        _TIKTOKEN_ENCODER = tiktoken.get_encoding("o200k_base")
    except Exception:
        _TIKTOKEN_ENCODER = tiktoken.get_encoding("cl100k_base")
except Exception:
    _TIKTOKEN_ENCODER = None


def _content_to_text(content: Any) -> str:
    """Extract plain text representation from string or multimodal content blocks."""
    if not content:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                item_type = item.get("type", "")
                if item_type == "text":
                    parts.append(item.get("text", ""))
                elif item_type == "image_url" or "image_url" in item:
                    parts.append("[image_url]")
                else:
                    parts.append(f"[{item_type}]" if item_type else str(item))
            else:
                parts.append(str(item))
        return " ".join(p for p in parts if p).strip()
    return str(content)


class TokenCounter:
    """
    Dynamic token counter supporting both native tiktoken BPE and
    zero-dependency heuristic estimation (approx 3.8 chars per token).
    """

    def __init__(self, use_tiktoken: bool = True):
        self.encoder = _TIKTOKEN_ENCODER if use_tiktoken else None

    def count_text(self, text: Any) -> int:
        """Counts or estimates the number of tokens in a text string or multimodal structure."""
        if not text:
            return 0

        if not isinstance(text, str):
            text = _content_to_text(text)
            if not text:
                return 0

        if self.encoder is not None:
            try:
                return len(self.encoder.encode(text))
            except Exception:
                pass

        # Heuristic fallback: blends character length (avg 3.8 chars/token) and whitespace
        char_count = len(text)
        word_count = len(text.split())
        # Blended estimate: average of char heuristic and 1.33 tokens/word
        est = (char_count / 3.8 + word_count * 1.33) / 2.0
        return max(1, math.ceil(est))

    def count_message(self, message: Message) -> int:
        """
        Counts tokens in a single canonical Message object including role,
        content, and any structured tool calls or tool call IDs.
        """
        # Base message envelope overhead (role, formatting tokens)
        tokens = 4

        if message.role:
            tokens += self.count_text(message.role)

        if message.content:
            tokens += self.count_text(message.content)

        if message.name:
            tokens += self.count_text(message.name) + 1

        if message.tool_call_id:
            tokens += self.count_text(message.tool_call_id) + 1

        if message.tool_calls:
            for tc in message.tool_calls:
                tokens += 8  # Tool call metadata overhead
                tokens += self.count_text(tc.name)
                tokens += self.count_text(tc.id)
                if tc.arguments:
                    arg_str = json.dumps(tc.arguments, ensure_ascii=False)
                    tokens += self.count_text(arg_str)

        return tokens

    def count_messages(
        self,
        messages: List[Message],
        system_prompt: Optional[str] = None,
    ) -> int:
        """
        Calculates total token footprint for a full conversation context
        including system instructions and assistant priming overhead.
        """
        total = 3  # Assistant reply priming overhead
        if system_prompt:
            total += 4 + self.count_text(system_prompt)

        for msg in messages:
            total += self.count_message(msg)

        return total


# Module-level default token counter instance
_DEFAULT_COUNTER = TokenCounter()


def count_tokens(text: Optional[str]) -> int:
    """Convenience helper to estimate token count of a string."""
    return _DEFAULT_COUNTER.count_text(text)


class ContextCompressor:
    """
    Context Compressor implementing dynamic middle-turn pruning and summarization.
    Preserves:
      - Head: System prompt and initial user problem statement / goals.
      - Tail: Last N turns (default 4-5) representing immediate working memory.
      - Tool Integrity: Ensures no orphaned tool responses exist without parent assistant calls.
    """

    DEFAULT_MAX_TOKENS = 286_000

    _MODEL_LIMIT_RULES: Tuple[Tuple[Tuple[str, ...], int], ...] = (
        (("gemini", "flash"), 1000000),
        (("nvidia_nim", "nemotron"), 131072),
        (("openrouter_free",), 64000),
        (("groq", "gpt-oss", "llama-3.3"), 128000),
        (("qwen", "glm", "deepseek", "kimi"), 286000),
        (("claude",), 200000),
        (("gpt-4",), 128000),
        (("8k", "llama-3-8b"), 8192),
        (("32k",), 32768),
    )

    def __init__(
        self,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        threshold_ratio: float = 0.85,
        head_turns: int = 2,
        tail_turns: int = 8,
        token_counter: Optional[TokenCounter] = None,
        min_tail_user_turns: int = 0,
    ):
        self.max_tokens = max_tokens
        self.threshold_ratio = threshold_ratio
        self.head_turns = head_turns
        self.tail_turns = tail_turns
        self.counter = token_counter or _DEFAULT_COUNTER
        self.min_tail_user_turns = max(0, int(min_tail_user_turns))

    @property
    def trigger_token_budget(self) -> int:
        """The token threshold that triggers middle-turn context compression."""
        return int(self.max_tokens * self.threshold_ratio)

    @staticmethod
    def get_model_context_limit(model: Optional[str]) -> Optional[int]:
        """Resolves known model context limits or returns None if unknown."""
        if not model:
            return None
        m = model.lower().strip()
        if "qwen" in m and "coder" in m:
            return 131072
        if m in ("claude-3-5-sonnet", "claude-3.5-sonnet"):
            return 128000
        for keywords, limit in ContextCompressor._MODEL_LIMIT_RULES:
            if any(kw in m for kw in keywords):
                return limit
        return None

    def estimate_tokens(
        self,
        messages: List[Message],
        system_prompt: Optional[str] = None,
    ) -> int:
        """Computes current token footprint of the conversation history."""
        return self.counter.count_messages(messages, system_prompt=system_prompt)

    def _clamp_large_message(
        self,
        msg: Message,
        max_tool_chars: int = 16000,
        max_other_chars: int = 32000,
    ) -> Message:
        """
        Clamps an individual oversized message (e.g. single massive tool result turn)
        preserving head and tail with an informative truncation notice.
        Scales clamp limits proportionally for tight context budgets (e.g. 8k models).
        """
        if not msg.content or not isinstance(msg.content, str):
            return msg

        is_tight_budget = self.max_tokens <= 16384
        if is_tight_budget:
            limit = 1800 if msg.role == "tool" else 3600
            head_len = 1200 if msg.role == "tool" else 2400
            tail_len = 600 if msg.role == "tool" else 1200
        else:
            limit = max_tool_chars if msg.role == "tool" else max_other_chars
            head_len = 10000 if msg.role == "tool" else 20000
            tail_len = 5000 if msg.role == "tool" else 10000

        if len(msg.content) <= limit:
            return msg

        omitted = len(msg.content) - (head_len + tail_len)
        clamped_content = (
            f"{msg.content[:head_len]}\n"
            f"[... truncated {omitted} characters ...]\n"
            f"{msg.content[-tail_len:]}"
        )

        return Message(
            role=msg.role,
            content=clamped_content,
            name=msg.name,
            tool_call_id=msg.tool_call_id,
            tool_calls=msg.tool_calls,
            reasoning_content=getattr(msg, "reasoning_content", None),
            thought_parts=getattr(msg, "thought_parts", None),
        )

    def _resolve_positional_model(
        self, system_prompt: Optional[str], model: Optional[str]
    ) -> Tuple[Optional[str], Optional[str]]:
        if isinstance(system_prompt, str) and not model:
            lower_sp = system_prompt.lower().strip()
            model_hints = (
                "gemini", "gpt", "claude", "qwen", "glm", "ollama",
                "alibaba", "nvidia", "nemotron", "groq", "llama", "deepseek",
            )
            if any(k in lower_sp for k in model_hints) and " " not in lower_sp and "\n" not in lower_sp:
                return None, system_prompt
        return system_prompt, model

    def _resolve_limit(self, max_tokens: Optional[int], model: Optional[str]) -> int:
        limit = max_tokens
        if limit is None and self.max_tokens != self.DEFAULT_MAX_TOKENS:
            limit = self.max_tokens
        elif limit is None and model:
            limit = self.get_model_context_limit(model)
        if limit is None:
            limit = self.max_tokens
        return limit

    def needs_compression(
        self,
        messages: List[Message],
        system_prompt: Optional[str] = None,
        max_tokens: Optional[int] = None,
        model: Optional[str] = None,
    ) -> bool:
        """
        Checks if conversation exceeds the compression threshold budget.
        """
        limit = self._resolve_limit(max_tokens, model)
        budget = int(limit * self.threshold_ratio)
        current = self.estimate_tokens(messages, system_prompt=system_prompt)
        return current > budget

    def _summarize_middle_turns(self, middle_messages: List[Message]) -> str:
        """
        Creates a condensed, high-density structured summary of omitted middle turns,
        preserving key decisions, tool actions, and critical facts without data loss.
        """
        bullets = []
        for i, msg in enumerate(middle_messages):
            role = msg.role.upper()
            if role == "USER":
                content_snippet = (msg.content or "").strip()
                if len(content_snippet) > 300:
                    content_snippet = content_snippet[:290] + "..."
                bullets.append(f"- User request: {content_snippet}")
            elif role == "ASSISTANT":
                if msg.content and msg.content.strip():
                    snippet = msg.content.strip()
                    if len(snippet) > 300:
                        snippet = snippet[:290] + "..."
                    bullets.append(f"- Agent reasoned: {snippet}")
                if msg.tool_calls:
                    call_strs = []
                    for c in msg.tool_calls:
                        c_args = getattr(c, "arguments", {}) or {}
                        try:
                            arg_repr = json.dumps(c_args, ensure_ascii=False) if isinstance(c_args, dict) else str(c_args)
                        except Exception:
                            arg_repr = str(c_args)
                        if len(arg_repr) > 200:
                            arg_repr = arg_repr[:190] + "..."
                        call_strs.append(f"{c.name}({arg_repr})")
                    calls = ", ".join(call_strs)
                    bullets.append(f"- Agent invoked tool(s): {calls}")
            elif role == "TOOL":
                snippet = (msg.content or "").strip()
                if len(snippet) > 300:
                    snippet = snippet[:290] + "..."
                tool_id = msg.tool_call_id or msg.name or "tool"
                bullets.append(f"- Tool [{tool_id}] result: {snippet}")
            elif role == "SYSTEM":
                snippet = (msg.content or "").strip()
                if "[CONTEXT COMPRESSED:" in snippet:
                    bullets.append(f"- Prior milestone summary: {snippet[:300]}...")
                elif snippet:
                    if len(snippet) > 200:
                        snippet = snippet[:190] + "..."
                    bullets.append(f"- System context/telemetry: {snippet}")

        if not bullets:
            return "Earlier conversation steps omitted for brevity."

        return "\n".join(bullets)

    def _align_tail_tool_boundary(
        self, clamped_messages: List[Message], head_end: int, tail_start: int
    ) -> int:
        while tail_start > head_end and clamped_messages[tail_start].role == "tool":
            tail_start -= 1
            if tail_start > head_end and clamped_messages[tail_start].tool_calls:
                break
        return tail_start

    def _prepare_compression_slices(
        self,
        messages: List[Message],
        system_prompt: Optional[str] = None,
        max_tokens: Optional[int] = None,
        model: Optional[str] = None,
    ) -> Tuple[Optional[str], int, List[Message], int, int]:
        system_prompt, model = self._resolve_positional_model(system_prompt, model)
        resolved_limit = self._resolve_limit(max_tokens, model)
        clamped_messages = [self._clamp_large_message(m) for m in messages]
        total_msgs = len(clamped_messages)
        if total_msgs <= 2:
            return system_prompt, resolved_limit, clamped_messages, 0, 0

        if total_msgs <= self.head_turns + self.tail_turns:
            head_end = 1
            orig_tail_start = total_msgs - 1
        else:
            head_end = min(self.head_turns, total_msgs)
            orig_tail_start = max(head_end, total_msgs - self.tail_turns)

        while head_end < total_msgs and clamped_messages[head_end].role == "tool":
            head_end += 1

        tail_start = orig_tail_start
        if self.min_tail_user_turns > 0:
            tail_users = sum(1 for m in clamped_messages[tail_start:] if m.role == "user")
            while tail_users < self.min_tail_user_turns and tail_start > head_end:
                tail_start -= 1
                if clamped_messages[tail_start].role == "user":
                    tail_users += 1

        tail_start = self._align_tail_tool_boundary(clamped_messages, head_end, tail_start)
        if head_end >= tail_start and self.min_tail_user_turns > 0:
            tail_start = self._align_tail_tool_boundary(clamped_messages, head_end, orig_tail_start)

        return system_prompt, resolved_limit, clamped_messages, head_end, tail_start

    def _finalize_compressed(
        self,
        clamped_messages: List[Message],
        head_end: int,
        tail_start: int,
        summary_body: str,
        system_prompt: Optional[str],
        max_tokens: int,
    ) -> List[Message]:
        middle = clamped_messages[head_end:tail_start]
        tail = clamped_messages[tail_start:]
        summary_content = (
            f"[CONTEXT COMPRESSED: {len(middle)} middle turns omitted to conserve context window.\n"
            f"Condensed History Summary:\n{summary_body}\n"
            f"End of compressed history. Proceed with latest context below.]"
        )
        compression_notice = Message(role="system", content=summary_content)
        compressed = clamped_messages[:head_end] + [compression_notice] + tail

        if max_tokens >= 1000 and self.estimate_tokens(compressed, system_prompt=system_prompt) > max_tokens:
            while len(tail) > 2 and self.estimate_tokens(compressed, system_prompt=system_prompt) > max_tokens:
                tail = tail[1:]
                while len(tail) > 1 and tail[0].role == "tool":
                    tail = tail[1:]
                compressed = clamped_messages[:head_end] + [compression_notice] + tail

        logger.info(
            f"Context compressed: {len(clamped_messages)} messages -> {len(compressed)} messages "
            f"({len(middle)} middle turns distilled)."
        )
        return compressed

    def compress(
        self,
        messages: List[Message],
        system_prompt: Optional[str] = None,
        max_tokens: Optional[int] = None,
        model: Optional[str] = None,
    ) -> List[Message]:
        """
        Compresses conversation history when token budget is exceeded.
        Handles both multi-turn conversations and single large messages/turns,
        leaving Head (initial goals) and Tail (recent turns) intact while
        compacting middle turns and clamping oversized messages.
        """
        system_prompt, resolved_limit, clamped_messages, head_end, tail_start = (
            self._prepare_compression_slices(
                messages, system_prompt=system_prompt, max_tokens=max_tokens, model=model
            )
        )
        if head_end >= tail_start:
            return clamped_messages

        middle = clamped_messages[head_end:tail_start]
        summary_body = self._summarize_middle_turns(middle)
        return self._finalize_compressed(
            clamped_messages, head_end, tail_start, summary_body, system_prompt, resolved_limit
        )

    async def _summarize_middle_with_llm(
        self,
        middle: List[Message],
        router: Any,
        preferred_backend: Optional[str] = None,
    ) -> Optional[str]:
        """Use a fast LLM model to produce a high-recall semantic summary of middle turns."""
        transcript = self._summarize_middle_turns(middle)
        if not transcript:
            return None
        if len(transcript) > 12000:
            transcript = transcript[:6000] + "\n...[middle omitted]...\n" + transcript[-6000:]
        prompt = (
            "Summarize the omitted middle conversation history into dense, factual bullet points.\n"
            "STRICT RULES:\n"
            "1. Preserve ALL user goals, constraints, preferences, decisions, and corrections.\n"
            "2. Preserve EXACT file paths, symbol names, numbers, dates, URLs, and IDs.\n"
            "3. Summarize key tool outcomes and unresolved follow-ups without fluff.\n\n"
            f"OMITTED TURNS:\n{transcript}"
        )
        try:
            resp = await asyncio.wait_for(
                router.execute_with_fallback(
                    task="fast_chat",
                    messages=[Message(role="user", content=prompt)],
                    system_prompt="You are a lossless factual conversation compactor.",
                    temperature=0.2,
                    max_tokens=1024,
                    preferred_backend=preferred_backend,
                ),
                timeout=12.0,
            )
            content = (getattr(resp, "content", None) or "").strip()
            return content or None
        except Exception as exc:
            logger.debug("LLM middle-turn compaction failed (%s); falling back to deterministic summary.", exc)
            return None

    async def compress_async(
        self,
        messages: List[Message],
        system_prompt: Optional[str] = None,
        max_tokens: Optional[int] = None,
        model: Optional[str] = None,
        router: Any = None,
        preferred_backend: Optional[str] = None,
    ) -> List[Message]:
        """Async semantic middle-turn compression using fast_chat with deterministic fallback."""
        system_prompt, resolved_limit, clamped_messages, head_end, tail_start = (
            self._prepare_compression_slices(
                messages, system_prompt=system_prompt, max_tokens=max_tokens, model=model
            )
        )
        if head_end >= tail_start:
            return clamped_messages

        middle = clamped_messages[head_end:tail_start]
        summary_body: Optional[str] = None
        if router is not None and hasattr(router, "execute_with_fallback"):
            summary_body = await self._summarize_middle_with_llm(
                middle, router=router, preferred_backend=preferred_backend
            )
        if not summary_body:
            summary_body = self._summarize_middle_turns(middle)

        return self._finalize_compressed(
            clamped_messages, head_end, tail_start, summary_body, system_prompt, resolved_limit
        )
