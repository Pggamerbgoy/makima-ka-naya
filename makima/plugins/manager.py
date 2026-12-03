"""Central Plugin Manager orchestrating manifest persistence, discovery, and tool registration."""

from __future__ import annotations

import importlib
import json
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from makima.plugins.manifest import PluginKind, PluginManifest
from makima.plugins.mcp_client import MCPManager
from makima.plugins.openapi_client import OpenAPIClient
from makima.tools.registry import ToolRegistry

logger = logging.getLogger("makima.plugins.manager")


class PluginManager:
    """Loads, saves, and activates Makima plugins (Local, MCP Stdio, MCP SSE, OpenAPI Actions)."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory.expanduser().resolve()
        self._mcp_manager = MCPManager()
        self._openapi_clients: Dict[str, OpenAPIClient] = {}
        self._active_tools: Dict[str, List[str]] = {}

    @property
    def secrets_path(self) -> Path:
        return self.directory / ".secrets.json"

    def _sanitize_plugin_id(self, plugin_id: str) -> str:
        if not isinstance(plugin_id, str):
            raise ValueError("Plugin ID must be a non-empty string.")
        raw = plugin_id.strip()
        if (
            not raw
            or "\x00" in raw
            or ".." in raw
            or "/" in raw
            or "\\" in raw
            or ":" in raw
            or os.path.splitdrive(raw)[0]
        ):
            raise ValueError("Invalid plugin ID: path traversal or separator characters are not allowed.")
        safe_id = re.sub(r"[^A-Za-z0-9._-]", "_", raw).strip(".")
        if not safe_id or safe_id in {".", ".."}:
            raise ValueError("Invalid plugin ID after sanitization.")
        folder = (self.directory / safe_id).resolve()
        try:
            rel = folder.relative_to(self.directory)
        except ValueError as exc:
            raise ValueError("Invalid plugin ID: escapes plugin directory.") from exc
        if folder == self.directory or len(rel.parts) != 1:
            raise ValueError("Invalid plugin ID: must resolve to a direct plugin subdirectory.")
        return safe_id

    @staticmethod
    def _atomic_write_text(path: Path, content: str, *, mode: Optional[int] = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            if mode is not None and os.name != "nt":
                os.chmod(temporary, mode)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _read_secrets(self) -> Dict[str, Dict[str, Any]]:
        if not self.secrets_path.is_file():
            return {}
        try:
            loaded = json.loads(self.secrets_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                return {}
            parsed: Dict[str, Dict[str, Any]] = {}
            for k, v in loaded.items():
                if not isinstance(v, dict):
                    continue
                entry: Dict[str, Any] = {}
                for sk, sv in v.items():
                    if isinstance(sv, dict):
                        entry[str(sk)] = {str(ek): str(ev) for ek, ev in sv.items()}
                    else:
                        entry[str(sk)] = str(sv)
                parsed[str(k)] = entry
            return parsed
        except Exception:
            return {}

    def _write_secrets(self, secrets: Dict[str, Dict[str, str]]) -> None:
        try:
            self._atomic_write_text(
                self.secrets_path,
                json.dumps(secrets, indent=2),
                mode=0o600,
            )
        except Exception as exc:
            logger.warning("Could not persist plugin secrets: %s", exc)

    def manifests(self) -> List[PluginManifest]:
        if not self.directory.exists():
            return []
        result: List[PluginManifest] = []
        secrets = self._read_secrets()

        for path in sorted(self.directory.glob("*/plugin.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                plugin_id = str(raw.get("id") or raw["name"])
                
                # Merge persisted server-side secrets without clobbering manifest header_name
                auth_cfg = dict(raw.get("auth_config") or {})
                env_cfg = {str(k): str(v) for k, v in (raw.get("env") or {}).items()}
                headers_cfg = {str(k): str(v) for k, v in (raw.get("headers") or {}).items()}
                if plugin_id in secrets:
                    for s_key, s_val in secrets[plugin_id].items():
                        if s_key == "__env__" and isinstance(s_val, dict):
                            env_cfg.update({str(ek): str(ev) for ek, ev in s_val.items()})
                        elif s_key == "__headers__" and isinstance(s_val, dict):
                            headers_cfg.update({str(hk): str(hv) for hk, hv in s_val.items()})
                        elif isinstance(s_val, str):
                            if s_key == "header_name" and auth_cfg.get("header_name"):
                                continue
                            auth_cfg[s_key] = s_val

                manifest = PluginManifest(
                    name=str(raw["name"]),
                    kind=str(raw.get("kind", "local")),
                    enabled=bool(raw.get("enabled", False)),
                    trusted=bool(raw.get("trusted", False)),
                    id=plugin_id,
                    description=str(raw.get("description", "")),
                    icon=raw.get("icon"),
                    version=str(raw.get("version", "1.0.0")),
                    author=raw.get("author"),
                    homepage=raw.get("homepage"),
                    module=raw.get("module"),
                    command=raw.get("command"),
                    args=tuple(str(item) for item in raw.get("args", [])),
                    env=env_cfg or None,
                    env_allowlist=tuple(str(item) for item in raw.get("env_allowlist", []) if str(item).strip()),
                    url=raw.get("url"),
                    headers=headers_cfg,
                    spec_url=raw.get("spec_url"),
                    spec_raw=raw.get("spec_raw"),
                    base_url=raw.get("base_url"),
                    auth_type=str(raw.get("auth_type", "none")),
                    auth_config=auth_cfg,
                    tools_count=len(self._active_tools.get(plugin_id, [])),
                    health=raw.get("health", "ready"),
                )
                result.append(manifest)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                logger.warning("Ignoring invalid plugin manifest %s: %s", path, exc)
        return result

    def get_manifest(self, plugin_id: str) -> Optional[PluginManifest]:
        safe_id = self._sanitize_plugin_id(plugin_id)
        raw_id = plugin_id.strip()
        for m in self.manifests():
            if m.id == safe_id or m.id == raw_id or m.name == raw_id:
                return m
        return None

    def save_manifest(self, manifest: PluginManifest, secret_token: Optional[str] = None) -> PluginManifest:
        plugin_id = self._sanitize_plugin_id(manifest.id or manifest.name)
        manifest.id = plugin_id
        folder = (self.directory / plugin_id).resolve()
        folder.mkdir(parents=True, exist_ok=True)

        # Always scrub sensitive credentials from the publicly readable plugin.json manifest
        safe_auth_cfg = dict(manifest.auth_config or {})
        for secret_key in ("token", "api_key"):
            if secret_key in safe_auth_cfg:
                safe_auth_cfg[secret_key] = ""

        secret_env = {
            str(k): str(v)
            for k, v in (manifest.env or {}).items()
            if PluginManifest.is_sensitive_key(str(k)) and str(v)
        }
        secret_headers = {
            str(k): str(v)
            for k, v in (manifest.headers or {}).items()
            if PluginManifest.is_sensitive_key(str(k)) and str(v)
        }
        if secret_token is not None or secret_env or secret_headers:
            secrets = self._read_secrets()
            entry = dict(secrets.get(plugin_id) or {})
            if secret_token is not None:
                entry["token"] = secret_token
                entry.pop("header_name", None)
            if secret_env:
                merged_env = dict(entry.get("__env__") or {}) if isinstance(entry.get("__env__"), dict) else {}
                merged_env.update(secret_env)
                entry["__env__"] = merged_env
            if secret_headers:
                merged_headers = dict(entry.get("__headers__") or {}) if isinstance(entry.get("__headers__"), dict) else {}
                merged_headers.update(secret_headers)
                entry["__headers__"] = merged_headers
            secrets[plugin_id] = entry
            self._write_secrets(secrets)

        payload = manifest.to_dict()
        # Do not write actual secret token to plugin.json
        payload["auth_config"] = safe_auth_cfg
        self._atomic_write_text(folder / "plugin.json", json.dumps(payload, indent=2))
        return manifest

    def delete_manifest(self, plugin_id: str) -> bool:
        safe_id = self._sanitize_plugin_id(plugin_id)
        folder = (self.directory / safe_id).resolve()
        folder.relative_to(self.directory)
        deleted = False
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            deleted = True
        
        # Also clean up secrets
        secrets = self._read_secrets()
        secrets_changed = False
        for key in {safe_id, plugin_id.strip()}:
            if key in secrets:
                del secrets[key]
                secrets_changed = True
        if secrets_changed:
            self._write_secrets(secrets)
        
        if safe_id in self._active_tools:
            del self._active_tools[safe_id]
        if safe_id in self._openapi_clients:
            del self._openapi_clients[safe_id]

        return deleted

    def load_local(self, registry: ToolRegistry) -> List[str]:
        loaded: List[str] = []
        for manifest in self.manifests():
            if manifest.kind != "local" or not manifest.enabled or not manifest.trusted or not manifest.module:
                continue
            try:
                module = importlib.import_module(manifest.module)
                registry.discover(module)
                loaded.append(manifest.name)
            except Exception as exc:
                logger.warning("Plugin '%s' failed to load: %s", manifest.name, exc)
        return loaded

    async def connect_mcp(self, registry: ToolRegistry) -> List[str]:
        loaded_plugins: List[str] = []
        for manifest in self.manifests():
            if manifest.kind not in ("mcp", "mcp_stdio", "mcp_sse") or not manifest.enabled or not manifest.trusted:
                continue
            tools = await self._mcp_manager.connect_manifest(manifest, registry)
            if tools:
                self._active_tools[manifest.id or manifest.name] = tools
                loaded_plugins.append(manifest.name)
        return loaded_plugins

    async def load_all(self, registry: ToolRegistry) -> Dict[str, List[str]]:
        """Loads all enabled plugins (Local, MCP, and OpenAPI) into the ToolRegistry."""
        results: Dict[str, List[str]] = {}

        # 1. Local Python plugins
        self.load_local(registry)

        # 2. MCP plugins
        for manifest in self.manifests():
            if not manifest.enabled or not manifest.trusted:
                continue
            m_id = manifest.id or manifest.name

            if manifest.kind in ("mcp", "mcp_stdio", "mcp_sse") or (manifest.command and not manifest.spec_url):
                tools = await self._mcp_manager.connect_manifest(manifest, registry)
                if tools:
                    self._active_tools[m_id] = tools
                    results[m_id] = tools

            # 3. OpenAPI plugins (ChatGPT Plugins & Custom Actions)
            elif manifest.kind == PluginKind.OPENAPI.value or manifest.spec_url or manifest.spec_raw:
                try:
                    client = OpenAPIClient(manifest)
                    tools = await client.load_tools(registry)
                    self._openapi_clients[m_id] = client
                    self._active_tools[m_id] = tools
                    results[m_id] = tools
                except Exception as exc:
                    logger.error("Failed to load OpenAPI plugin %s: %s", m_id, exc)

        return results

    async def close(self) -> None:
        await self._mcp_manager.close()
        for client in self._openapi_clients.values():
            await client.close()
        self._openapi_clients.clear()
        self._active_tools.clear()
