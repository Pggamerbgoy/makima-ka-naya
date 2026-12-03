"""MCP Client adapter for stdio and sse Model Context Protocol servers."""

from __future__ import annotations

import logging
import re
from contextlib import AsyncExitStack
from typing import Any, Dict, List, Optional

from makima.plugins.manifest import PluginManifest
from makima.tools.registry import Tool, ToolRegistry

logger = logging.getLogger("makima.plugins.mcp")


BASELINE_MCP_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "NODE_EXTRA_CA_CERTS",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
)


def build_mcp_subprocess_env(
    manifest: PluginManifest,
    parent_env: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """
    Constructs an isolated environment dictionary for MCP stdio subprocesses.
    Never inherits arbitrary parent secrets (AWS/OpenAI/Gemini keys, etc.) —
    only safe OS runtime variables + explicit manifest.env_allowlist + manifest.env.
    """
    import os

    source_env = parent_env if parent_env is not None else os.environ
    isolated: Dict[str, str] = {}

    for key in BASELINE_MCP_ENV_KEYS:
        val = source_env.get(key)
        if val is not None:
            isolated[key] = val

    # Explicit per-plugin allowlisted host environment variables
    allowlisted = {str(k).strip() for k in (getattr(manifest, "env_allowlist", None) or ()) if str(k).strip()}
    for key in allowlisted:
        val = source_env.get(key)
        if val is not None:
            isolated[key] = val

    # Explicit manifest env values (skipping empty placeholder strings unless overridden below)
    if manifest.env:
        for k, v in manifest.env.items():
            key_str = str(k)
            val_str = str(v) if v is not None else ""
            if val_str:
                isolated[key_str] = val_str
            elif key_str in allowlisted and key_str in source_env:
                isolated[key_str] = source_env[key_str]

    # Bridge GitHub token ONLY from explicit plugin auth_config or allowlisted host env keys
    low_name = f"{manifest.name} {manifest.id or ''}".lower()
    if any(k in low_name for k in ("github", "git")):
        can_use_host_token = bool(
            allowlisted & {"GITHUB_TOKEN", "GITHUB_PERSONAL_ACCESS_TOKEN"}
        )
        saved_token = (manifest.auth_config or {}).get("token") or ""
        if not saved_token and can_use_host_token:
            saved_token = (
                source_env.get("GITHUB_TOKEN")
                or source_env.get("GITHUB_PERSONAL_ACCESS_TOKEN")
                or ""
            )
        if saved_token:
            isolated.setdefault("GITHUB_PERSONAL_ACCESS_TOKEN", saved_token)
            isolated.setdefault("GITHUB_TOKEN", saved_token)

    return isolated


class MCPManager:
    """Manages active MCP client connections across stdio and sse."""

    def __init__(self) -> None:
        self._stack: Optional[AsyncExitStack] = None
        self._clients: Dict[str, Any] = {}
        self._registered_tools: Dict[str, List[str]] = {}

    _META_SCHEMA_KEYS = {"$schema", "$id", "$comment", "$vocabulary", "$anchor", "$dynamicAnchor"}

    async def _ensure_stack(self) -> AsyncExitStack:
        if self._stack is None:
            self._stack = AsyncExitStack()
            await self._stack.__aenter__()
        return self._stack

    @staticmethod
    def _infer_domain_tags(manifest: PluginManifest) -> List[str]:
        domain_tags = ["plugin", "mcp", manifest.name, manifest.id or ""]
        low_check = f"{manifest.name} {manifest.id} {manifest.description}".lower()
        if any(k in low_check for k in ("github", "git", "repo", "pull request")):
            domain_tags.extend(["github", "git", "developer", "repositories", "code"])
        elif any(k in low_check for k in ("sqlite", "sql", "database", "postgres", "db")):
            domain_tags.extend(["database", "sql", "sqlite", "query"])
        elif any(k in low_check for k in ("fetch", "web", "scrape", "markdown")):
            domain_tags.extend(["web", "fetch", "scrape", "markdown"])
        return domain_tags

    @classmethod
    def _extract_annotations(cls, remote_tool: Any) -> Optional[Dict[str, Any]]:
        raw_ann = getattr(remote_tool, "annotations", None)
        if raw_ann is None:
            return None
        if isinstance(raw_ann, dict):
            return dict(raw_ann)
        if hasattr(raw_ann, "model_dump"):
            return raw_ann.model_dump(exclude_none=True)
        return {
            k: getattr(raw_ann, k)
            for k in ("title", "readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
            if getattr(raw_ann, k, None) is not None
        }

    def _register_remote_tool(
        self,
        manifest: PluginManifest,
        remote_tool: Any,
        session: Any,
        registry: ToolRegistry,
        domain_tags: Optional[List[str]] = None,
    ) -> str:
        tags = domain_tags if domain_tags is not None else self._infer_domain_tags(manifest)
        clean_prefix = re.sub(r"[^a-zA-Z0-9_]+", "_", manifest.id or manifest.name).strip("_")
        clean_tool_name = re.sub(r"[^a-zA-Z0-9_]+", "_", str(remote_tool.name)).strip("_")
        name = f"mcp_{clean_prefix}_{clean_tool_name}"

        raw_schema = getattr(remote_tool, "inputSchema", None) or {"type": "object", "properties": {}}
        if isinstance(raw_schema, dict):
            schema = {k: v for k, v in raw_schema.items() if str(k) not in self._META_SCHEMA_KEYS}
        else:
            schema = raw_schema

        ann_dict = self._extract_annotations(remote_tool)
        read_only_hint = bool(ann_dict.get("readOnlyHint")) if ann_dict else False
        if ann_dict is not None and "destructiveHint" in ann_dict:
            destructive_hint = bool(ann_dict["destructiveHint"])
        else:
            # Per MCP ToolAnnotations spec, destructiveHint defaults to True when not readOnlyHint
            destructive_hint = not read_only_hint
        idempotent_hint = ann_dict.get("idempotentHint") if ann_dict else None
        if ann_dict is not None and "openWorldHint" in ann_dict:
            open_world_hint = ann_dict["openWorldHint"]
        else:
            open_world_hint = True

        if read_only_hint:
            requires_approval: Optional[bool] = False
        elif destructive_hint:
            requires_approval = True
        elif ann_dict is not None and ann_dict.get("destructiveHint") is False:
            requires_approval = False
        else:
            requires_approval = True

        def make_invoker(target_session: Any, target_name: str):
            async def invoke(*pos_args: Any, **kwargs: Any) -> Any:
                call_args = dict(kwargs)
                if pos_args and isinstance(pos_args[0], dict):
                    call_args.update(pos_args[0])
                result = await target_session.call_tool(target_name, call_args)
                if getattr(result, "structured_content", None) is not None:
                    return result.structured_content
                text_parts = []
                for item in getattr(result, "content", []):
                    if hasattr(item, "text"):
                        text_parts.append(item.text)
                    else:
                        text_parts.append(str(item))
                return "\n".join(text_parts) if text_parts else "Success"

            return invoke

        registry.register_tool(Tool(
            name=name,
            description=str(getattr(remote_tool, "description", "") or remote_tool.name),
            fn=make_invoker(session, remote_tool.name),
            tags=list(set(tags)),
            parameters_schema=schema,
            is_async=True,
            parallel_safe=read_only_hint,
            read_only=read_only_hint,
            destructive=destructive_hint,
            idempotent=idempotent_hint if isinstance(idempotent_hint, bool) else None,
            open_world=open_world_hint if isinstance(open_world_hint, bool) else None,
            requires_approval=requires_approval,
            mcp_annotations=ann_dict,
        ))
        return name

    async def connect_manifest(self, manifest: PluginManifest, registry: ToolRegistry) -> List[str]:
        """Connects an MCP manifest (stdio or sse) and registers tools."""
        try:
            import shutil
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError:
            logger.info("mcp python library is not installed; skipping MCP plugin %s", manifest.name)
            return []

        stack = await self._ensure_stack()
        tools_loaded: List[str] = []

        try:
            session = None
            if manifest.kind in ("mcp", "mcp_stdio") or (manifest.command and not manifest.url):
                if not manifest.command:
                    return []

                # Resolve executable for Windows (e.g. npx -> npx.cmd)
                cmd = shutil.which(manifest.command) or manifest.command

                # Isolated subprocess environment (explicit baseline + allowlist only)
                env = build_mcp_subprocess_env(manifest)

                server = StdioServerParameters(
                    command=cmd,
                    args=list(manifest.args),
                    env=env,
                )
                read_stream, write_stream = await stack.enter_async_context(stdio_client(server))
                session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
                await session.initialize()

            elif manifest.kind == "mcp_sse" and manifest.url:
                try:
                    from mcp.client.sse import sse_client
                    read_stream, write_stream = await stack.enter_async_context(sse_client(manifest.url, headers=manifest.headers))
                    session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
                    await session.initialize()
                except (ImportError, AttributeError) as sse_err:
                    logger.warning("MCP SSE transport not available in current mcp version: %s", sse_err)
                    return []
            else:
                return []

            if session is None:
                return []

            listed = await session.list_tools()
            self._clients[manifest.name] = session
            domain_tags = self._infer_domain_tags(manifest)
            tool_names: List[str] = []
            for remote_tool in listed.tools:
                registered_name = self._register_remote_tool(
                    manifest=manifest,
                    remote_tool=remote_tool,
                    session=session,
                    registry=registry,
                    domain_tags=domain_tags,
                )
                tool_names.append(registered_name)
                tools_loaded.append(registered_name)

            self._registered_tools[manifest.name] = tool_names
            logger.info("Successfully connected MCP plugin '%s' with %d tools: %s", manifest.name, len(tools_loaded), tool_names)
            return tools_loaded
        except Exception as exc:
            logger.warning("MCP server '%s' failed to connect: %s", manifest.name, exc, exc_info=True)
            return []

    async def close(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
            self._stack = None
            self._clients.clear()
            self._registered_tools.clear()
