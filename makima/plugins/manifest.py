"""Plugin Manifest and type definitions for Makima Extensibility Hub."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class PluginKind(str, Enum):
    LOCAL = "local"
    MCP_STDIO = "mcp_stdio"
    MCP_SSE = "mcp_sse"
    OPENAPI = "openapi"


@dataclass
class PluginManifest:
    name: str
    kind: str = "local"
    enabled: bool = True
    trusted: bool = True
    id: Optional[str] = None
    description: str = ""
    icon: Optional[str] = None
    version: str = "1.0.0"
    author: Optional[str] = None
    homepage: Optional[str] = None
    
    # For local python plugins:
    module: Optional[str] = None
    
    # For mcp_stdio:
    command: Optional[str] = None
    args: tuple[str, ...] = ()
    env: Optional[Dict[str, str]] = None
    env_allowlist: tuple[str, ...] = ()
    
    # For mcp_sse:
    url: Optional[str] = None
    headers: Dict[str, str] = field(default_factory=dict)
    
    # For openapi (ChatGPT plugins & GPT Actions):
    spec_url: Optional[str] = None
    spec_raw: Optional[Dict[str, Any]] = None
    base_url: Optional[str] = None
    auth_type: str = "none"  # "none", "bearer", "api_key", "basic"
    auth_config: Dict[str, str] = field(default_factory=dict)
    
    # Telemetry & status:
    tools_count: int = 0
    health: str = "ready"
    last_error: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.id:
            object.__setattr__(self, "id", self.name)
        if isinstance(self.args, list):
            object.__setattr__(self, "args", tuple(self.args))
        if isinstance(self.env_allowlist, list):
            object.__setattr__(self, "env_allowlist", tuple(str(x) for x in self.env_allowlist if str(x).strip()))

    @staticmethod
    def is_sensitive_key(key: str) -> bool:
        upper = str(key or "").strip().upper()
        return any(tok in upper for tok in ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "AUTH", "CREDENTIAL"))

    def to_dict(self) -> Dict[str, Any]:
        redacted_env = {
            k: ("" if self.is_sensitive_key(k) else v)
            for k, v in (self.env or {}).items()
        }
        redacted_headers = {
            k: ("" if self.is_sensitive_key(k) else v)
            for k, v in (self.headers or {}).items()
        }
        return {
            "id": self.id or self.name,
            "name": self.name,
            "kind": self.kind,
            "enabled": self.enabled,
            "trusted": self.trusted,
            "description": self.description,
            "icon": self.icon,
            "version": self.version,
            "author": self.author,
            "homepage": self.homepage,
            "module": self.module,
            "command": self.command,
            "args": list(self.args),
            "env": redacted_env,
            "env_allowlist": list(self.env_allowlist),
            "url": self.url,
            "headers": redacted_headers,
            "spec_url": self.spec_url,
            "spec_raw": self.spec_raw,
            "base_url": self.base_url,
            "auth_type": self.auth_type,
            "auth_configured": bool(self.auth_config and any(self.auth_config.values())),
            "tools_count": self.tools_count,
            "health": self.health,
            "last_error": self.last_error,
        }
