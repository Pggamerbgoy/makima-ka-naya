"""
Makima v2 — Dynamic Markdown Skills Engine.
Architectural Pattern: Modular skills loader parsing YAML frontmatter and markdown instructions.
Rule 6: Clean, modular Makima v2 code. Zero copy-paste from v1.
Rule 7: Library-first using pathlib, yaml (pyyaml), and pydantic.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import yaml

from makima.core.guardrails import Guardrails

logger = logging.getLogger(__name__)

MAX_SKILL_MARKDOWN_CHARS = 8192
MIN_SKILL_BODY_CHARS = 40
MAX_SKILL_TRANSCRIPT_CHARS = 6000
_WINDOWS_RESERVED_STEMS = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

_SKILL_SYNTHESIS_SYSTEM_PROMPT = (
    "You synthesize reusable procedural Markdown skills for NEURIX AI from successful multi-step runs.\n"
    "Output ONLY a single valid Markdown document with YAML frontmatter, OR the exact word SKIP.\n"
    "Rules:\n"
    "1. Output SKIP if the run is one-off, trivial, conversational, incomplete, or duplicates an existing skill.\n"
    "2. Required YAML frontmatter keys: name (lowercase slug, e.g. deploy_fastapi_app), "
    "description (10-300 chars), tags (non-empty list of 1-10 short strings), version (\"1.0.0\").\n"
    "3. Write clear, reusable step-by-step instructions in the Markdown body (>= 40 chars, total <= 8192 chars).\n"
    "4. NEVER include API keys, tokens, passwords, emails, IP addresses, or user-specific secrets.\n"
)


@dataclass
class Skill:
    """Represents a procedural capability or operating procedure for Makima agents."""
    name: str
    description: str = ""
    tags: List[str] = field(default_factory=list)
    version: str = "1.0.0"
    body: str = ""
    path: Optional[Path] = None

    def to_markdown(self) -> str:
        """Reconstructs the full markdown file with YAML frontmatter."""
        tags_list = [str(t).strip() for t in (self.tags or []) if t is not None and str(t).strip()]
        meta = {
            "name": self.name,
            "description": self.description or "",
            "tags": tags_list,
            "version": self.version or "1.0.0",
        }
        yaml_str = yaml.safe_dump(meta, sort_keys=False).strip()
        body_str = (self.body or "").strip()
        return f"---\n{yaml_str}\n---\n\n{body_str}\n"

    def to_prompt_entry(self) -> str:
        """Formats the skill as a markdown section for LLM system prompt injection."""
        tags_list = [str(t).strip() for t in (self.tags or []) if t is not None and str(t).strip()]
        tags_str = ", ".join(tags_list) if tags_list else "none"
        header = f"### Skill: {self.name}"
        if self.description:
            header += f"\n**Description**: {self.description}"
        header += f"\n**Tags**: {tags_str}"
        return f"{header}\n\n{(self.body or '').strip()}"


class SkillsLoader:
    """
    Scans configured skills directories for '**/*.md' or '**/SKILL.md' files,
    parses YAML frontmatter, and provides fast search and prompt synthesis.
    """

    def __init__(
        self,
        skills_dir: Optional[Union[str, Path]] = None,
        extra_paths: Optional[List[Union[str, Path]]] = None,
    ):
        if skills_dir is not None:
            self.skills_dir = Path(skills_dir).expanduser().resolve()
        else:
            try:
                from makima.config import get_settings
                self.skills_dir = get_settings().skills_dir_path
            except Exception:
                self.skills_dir = (Path.home() / ".makima" / "skills").resolve()

        self.extra_paths: List[Path] = [
            Path(p).expanduser().resolve() for p in (extra_paths or [])
        ]
        self._cache: Dict[str, Skill] = {}
        self._loaded: bool = False

    def _parse_file(self, file_path: Path) -> Optional[Skill]:
        """Reads a markdown file, parses frontmatter and body, returning a Skill instance."""
        try:
            content = file_path.read_text(encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to read skill file %s: %s", file_path, exc)
            return None

        norm = content.replace("\r\n", "\n").strip()
        meta: Dict[str, Any] = {}
        body: str = ""

        # Match YAML frontmatter between leading --- delimiters
        frontmatter_match = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n(.*))?$", norm, re.DOTALL)
        if frontmatter_match:
            try:
                loaded_meta = yaml.safe_load(frontmatter_match.group(1))
                meta = loaded_meta if isinstance(loaded_meta, dict) else {}
            except Exception as yaml_err:
                logger.warning("YAML parse error in %s: %s", file_path, yaml_err)
                meta = {}
            body = (frontmatter_match.group(2) or "").strip()
        else:
            # Fallback: check first header for name, rest as body
            body = norm
            lines = [l.strip() for l in norm.splitlines() if l.strip()]
            if lines and lines[0].startswith("# "):
                derived_name = lines[0].lstrip("# ").strip().lower().replace(" ", "_")
                meta["name"] = derived_name

        # Resolve skill name
        default_name = (
            file_path.parent.name
            if file_path.stem.upper() == "SKILL"
            else file_path.stem
        )
        name = str(meta.get("name") or default_name).strip()
        description = str(meta.get("description") or "").strip()
        tags_raw = meta.get("tags")
        if isinstance(tags_raw, list):
            tags = [str(t).strip() for t in tags_raw if t is not None and str(t).strip()]
        elif isinstance(tags_raw, str):
            tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
        else:
            tags = []
        version = str(meta.get("version") or "1.0.0").strip()

        return Skill(
            name=name,
            description=description,
            tags=tags,
            version=version,
            body=body,
            path=file_path,
        )

    def load_all(self, force_reload: bool = False) -> Dict[str, Skill]:
        """
        Scans all configured skill directories and loads all markdown skills.
        Caches results unless force_reload is True.
        """
        if self._loaded and not force_reload:
            return dict(self._cache)

        skills: Dict[str, Skill] = {}
        all_dirs: List[Path] = [self.skills_dir] + self.extra_paths

        for base_dir in all_dirs:
            if not base_dir.exists():
                continue

            # Find all markdown files (supports both <name>/SKILL.md and <name>.md)
            for md_file in sorted(base_dir.rglob("*.md")):
                if md_file.name.startswith("."):
                    continue
                skill = self._parse_file(md_file)
                if skill and skill.name:
                    skills[skill.name] = skill

        self._cache = skills
        self._loaded = True
        return dict(self._cache)

    def reload(self) -> int:
        """Forces a reload of all skills from disk and returns the total count."""
        skills = self.load_all(force_reload=True)
        return len(skills)

    def get_skill(self, name: str) -> Optional[Skill]:
        """Retrieves a skill by name (exact or case-insensitive)."""
        if not name or not isinstance(name, str):
            return None
        clean_name = name.strip()
        if not clean_name:
            return None

        if not self._loaded:
            self.load_all()

        if clean_name in self._cache:
            return self._cache[clean_name]

        lower = clean_name.lower()
        for k, v in self._cache.items():
            if k.lower() == lower:
                return v
        return None

    def search_skills(self, query: str = "", tags: Optional[List[str]] = None) -> List[Skill]:
        """
        Searches skills by text query in name/description/body/tags and/or tag filter.
        Returns an empty list when both query and tags are empty.
        """
        q_lower = query.lower().strip() if isinstance(query, str) and query else ""
        if isinstance(tags, str):
            raw_tags = [tags]
        else:
            raw_tags = tags or []
        target_tags = {
            str(t).lower().strip()
            for t in raw_tags
            if t is not None and str(t).strip()
        }

        if not q_lower and not target_tags:
            return []

        if not self._loaded:
            self.load_all()

        results: List[Skill] = []
        for skill in self._cache.values():
            s_tags = [
                str(t).lower().strip()
                for t in (skill.tags or [])
                if t is not None and str(t).strip()
            ]
            # Check tags
            if target_tags and not (target_tags & set(s_tags)):
                continue

            # Check query string
            if q_lower:
                s_name = (skill.name or "").lower()
                s_desc = (skill.description or "").lower()
                s_body = (skill.body or "").lower()
                text_match = (
                    q_lower in s_name
                    or q_lower in s_desc
                    or q_lower in s_body
                    or any(q_lower in t for t in s_tags)
                )
                if not text_match:
                    continue

            results.append(skill)

        return results

    def build_system_prompt_section(
        self,
        skills: Optional[List[Skill]] = None,
        max_tokens_estimate: Optional[int] = None,
    ) -> str:
        """
        Constructs an optimized system prompt section containing active skills.
        """
        if max_tokens_estimate is not None and max_tokens_estimate <= 0:
            return ""

        if skills is None:
            if not self._loaded:
                self.load_all()
            skills = list(self._cache.values())

        if not skills:
            return ""

        entries: List[str] = []
        current_chars = 0
        max_chars = (max_tokens_estimate * 4) if max_tokens_estimate is not None else None

        for skill in skills:
            entry = skill.to_prompt_entry()
            if max_chars is not None and (current_chars + len(entry) > max_chars):
                break
            entries.append(entry)
            current_chars += len(entry)

        if not entries:
            return ""

        header = "## Active Learned Skills\n\nThe following specialized procedural skills are loaded and available:\n\n"
        return header + "\n\n".join(entries)

    @staticmethod
    def _sanitize_skill_slug(raw_name: Any) -> Optional[str]:
        """Normalize a skill name into a path-traversal-safe slug, or return None."""
        if not isinstance(raw_name, str):
            return None
        if any(bad in raw_name for bad in ("/", "\\", "..", "\x00")):
            return None
        slug = re.sub(r"[^a-z0-9_-]+", "_", raw_name.strip().lower()).strip("._-")
        if (
            not slug
            or slug in {".", ".."}
            or slug in _WINDOWS_RESERVED_STEMS
            or not (3 <= len(slug) <= 64)
        ):
            return None
        return slug

    @staticmethod
    def _strip_outer_markdown_fence(raw_text: str) -> str:
        """Strip a single outermost ``` / ```markdown / ```md fence if present."""
        norm = (raw_text or "").replace("\r\n", "\n").strip()
        lines = norm.splitlines()
        if len(lines) >= 2:
            first = lines[0].strip().lower()
            last = lines[-1].strip()
            if first in {"```", "```markdown", "```md"} and last == "```":
                return "\n".join(lines[1:-1]).strip()
        return norm

    @staticmethod
    def _field(obj: Any, key: str, default: Any = None) -> Any:
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)

    @classmethod
    def _summarize_message_for_skill(cls, msg: Any) -> Optional[str]:
        """Format a Message object or dict into a compact transcript line."""
        role = str(cls._field(msg, "role", "") or "").strip()
        content = str(cls._field(msg, "content", "") or "").strip()
        tool_calls = cls._field(msg, "tool_calls") or []
        name = str(cls._field(msg, "name", "") or "").strip()

        parts: List[str] = [content[:320]] if content else []
        for tc in tool_calls:
            tc_name = cls._field(tc, "name", "")
            tc_args = cls._field(tc, "arguments", {})
            if tc_name:
                parts.append(f"call:{tc_name}({str(tc_args)[:140]})")
        if not parts:
            return None
        label = f"{role}:{name}" if role == "tool" and name else (role or "turn")
        return f"[{label}] " + " | ".join(parts)

    def _build_synthesis_transcript(
        self,
        prompt: str,
        messages: Sequence[Any],
        final_response: str,
    ) -> str:
        """Build a bounded run summary plus existing skill names for deduplication."""
        existing = ", ".join(sorted(self._cache.keys())[:40]) or "none"
        lines: List[str] = [
            f"Existing skills: {existing}",
            f"User goal: {prompt.strip()[:800]}",
            "Run trace:",
        ]
        for msg in list(messages)[-16:]:
            entry = self._summarize_message_for_skill(msg)
            if entry:
                lines.append(entry)
        if final_response and str(final_response).strip():
            lines.append(f"Final outcome: {str(final_response).strip()[:1000]}")
        transcript = "\n".join(lines)
        return transcript[:MAX_SKILL_TRANSCRIPT_CHARS]

    @staticmethod
    def _validate_skill_tags(tags_raw: Any, guardrails: Guardrails) -> Optional[List[str]]:
        """Normalize, secret-filter, and validate skill tags."""
        if isinstance(tags_raw, list):
            raw_list = tags_raw
        elif isinstance(tags_raw, str):
            raw_list = tags_raw.split(",")
        else:
            return None
        tags: List[str] = []
        for item in raw_list:
            if item is None:
                continue
            raw_tag = str(item).strip()
            if not raw_tag:
                continue
            filtered = guardrails.filter_secrets(raw_tag).strip()
            if not filtered or "[REDACTED" in filtered or len(filtered) > 40:
                return None
            tags.append(filtered)
        if not (1 <= len(tags) <= 10):
            return None
        return tags

    @staticmethod
    def _validate_skill_version(raw_version: Any, guardrails: Guardrails) -> Optional[str]:
        """Normalize, secret-filter, and validate skill version string."""
        ver_text = str(raw_version or "1.0.0").strip() or "1.0.0"
        filtered = guardrails.filter_secrets(ver_text).strip()
        if not filtered or "[REDACTED" in filtered or len(filtered) > 32:
            return None
        return filtered

    def _validate_skill_metadata(
        self,
        meta: Any,
        guardrails: Guardrails,
    ) -> Optional[Tuple[str, str, List[str], str]]:
        """Validate required frontmatter fields (name, description, tags, version)."""
        if not isinstance(meta, dict):
            return None
        slug = self._sanitize_skill_slug(meta.get("name", ""))
        if not slug:
            return None
        raw_desc = meta.get("description")
        if not isinstance(raw_desc, str):
            return None
        desc = guardrails.filter_secrets(raw_desc.strip()).strip()
        if not (10 <= len(desc) <= 300):
            return None

        tags = self._validate_skill_tags(meta.get("tags"), guardrails)
        if tags is None:
            return None

        version = self._validate_skill_version(meta.get("version"), guardrails)
        if version is None:
            return None
        return slug, desc, tags, version

    def _has_skill_conflict(self, slug: str, target_path: Path, base_dir: Path) -> bool:
        """Return True if a skill with this slug already exists in cache or on disk."""
        for existing_name in self._cache:
            if existing_name.lower() == slug or self._sanitize_skill_slug(existing_name) == slug:
                return True
        return target_path.exists() or (base_dir / slug / "SKILL.md").exists()

    def _parse_and_validate_synthesized_skill(self, raw_text: str) -> Optional[Skill]:
        """Parse and strictly validate LLM-synthesized Markdown skill output."""
        cleaned = self._strip_outer_markdown_fence(raw_text)
        if not cleaned or cleaned.upper() == "SKIP" or len(cleaned) > MAX_SKILL_MARKDOWN_CHARS:
            return None

        match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.+)$", cleaned, re.DOTALL)
        if not match:
            return None
        try:
            meta = yaml.safe_load(match.group(1))
        except Exception:
            return None

        guardrails = Guardrails()
        validated = self._validate_skill_metadata(meta, guardrails)
        if validated is None:
            return None
        slug, desc, tags, version = validated

        body = guardrails.filter_secrets(match.group(2).strip()).strip()
        if len(body) < MIN_SKILL_BODY_CHARS:
            return None

        base_dir = self.skills_dir.resolve()
        target_path = (base_dir / f"{slug}.md").resolve()
        if target_path.parent != base_dir or not target_path.is_relative_to(base_dir):
            return None
        if self._has_skill_conflict(slug, target_path, base_dir):
            return None

        skill = Skill(
            name=slug,
            description=desc,
            tags=tags,
            version=version,
            body=body,
            path=target_path,
        )
        if len(skill.to_markdown()) > MAX_SKILL_MARKDOWN_CHARS:
            return None
        return skill

    def _write_skill_exclusively(self, skill: Skill) -> bool:
        """Atomically persist a validated skill file using exclusive creation and reload cache."""
        if skill.path is None:
            return False
        rendered = skill.to_markdown()
        if len(rendered) > MAX_SKILL_MARKDOWN_CHARS:
            return False
        base_dir = self.skills_dir.resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        target_path = skill.path.resolve()
        if target_path.parent != base_dir or not target_path.is_relative_to(base_dir):
            return False
        try:
            with open(target_path, mode="x", encoding="utf-8") as fh:
                fh.write(rendered)
        except FileExistsError:
            return False
        self.reload()
        return True

    async def synthesize_skill_from_run(
        self,
        *,
        prompt: str,
        messages: Sequence[Any],
        final_response: str = "",
        router: Optional[Any] = None,
        preferred_backend: Optional[str] = None,
    ) -> Optional[Skill]:
        """Synthesize, validate, and exclusively persist a reusable Markdown skill from a completed run."""
        if not isinstance(prompt, str) or not prompt.strip():
            return None
        if router is None or not callable(getattr(router, "execute_with_fallback", None)):
            return None
        if not messages and not str(final_response or "").strip():
            return None

        try:
            if not self._loaded:
                await asyncio.to_thread(self.load_all)

            from makima.provider.adapters.base import Message

            transcript = self._build_synthesis_transcript(prompt, messages, final_response)
            call_kwargs: Dict[str, Any] = {
                "task": "fast_chat",
                "messages": [Message(role="user", content=transcript)],
                "system_prompt": _SKILL_SYNTHESIS_SYSTEM_PROMPT,
                "tools": None,
                "temperature": 0.2,
                "max_tokens": 900,
                "enable_thinking": False,
            }
            if preferred_backend:
                call_kwargs["preferred_backend"] = preferred_backend

            resp = await router.execute_with_fallback(**call_kwargs)
            raw_output = getattr(resp, "content", None) or ""
            skill = self._parse_and_validate_synthesized_skill(raw_output)
            if skill is None:
                return None

            written = await asyncio.to_thread(self._write_skill_exclusively, skill)
            return skill if written else None
        except Exception as exc:
            logger.debug("Skill synthesis skipped: %s", exc)
            return None


# ---------------------------------------------------------------------------
# Global Loader Accessor
# ---------------------------------------------------------------------------

_GLOBAL_LOADER: Optional[SkillsLoader] = None


def get_skills_loader(
    skills_dir: Optional[Union[str, Path]] = None,
    reset: bool = False,
) -> SkillsLoader:
    """Returns or initializes the singleton SkillsLoader instance."""
    global _GLOBAL_LOADER
    if _GLOBAL_LOADER is None or reset or skills_dir is not None:
        _GLOBAL_LOADER = SkillsLoader(skills_dir=skills_dir)
    return _GLOBAL_LOADER
