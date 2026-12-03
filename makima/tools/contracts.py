"""Provider-neutral contracts for tool execution.

The model sees a compact, JSON-serializable result.  The runtime keeps the
contract independent from OpenAI, Gemini, MCP, or any other provider wire
format so adapters can evolve without changing tool implementations.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict


class ToolResult(BaseModel):
    """Normalized result returned by the Makima tool runtime."""

    model_config = ConfigDict(extra="forbid")

    success: bool
    status: str
    tool: str
    data: Any = None
    message: str = ""
    error_code: Optional[str] = None
    retryable: bool = False
    suggested_fallback: Optional[str] = None
    verified: Optional[bool] = None

    def to_model_text(self, *, legacy_prefix: Optional[str] = None) -> str:
        """Serialize for a tool message while retaining legacy diagnostics."""
        payload = self.model_dump(mode="json", exclude_none=True)
        if legacy_prefix:
            payload["legacy_diagnostic"] = legacy_prefix
        return json.dumps(payload, ensure_ascii=False, default=str)


def validate_output_schema(value: Any, schema: Optional[Dict[str, Any]]) -> Optional[str]:
    """Validate the portable JSON-schema subset used by local tool outputs.

    This intentionally covers the safe, provider-neutral subset used by Makima:
    objects, arrays, primitive types, required fields, enums, and nullability.
    Providers may advertise richer schemas, but local execution must never depend
    on a provider-specific validator being installed.
    """
    if not schema:
        return None

    def check(item: Any, node: Dict[str, Any], path: str) -> Optional[str]:
        if "anyOf" in node:
            errors = [check(item, branch, path) for branch in node["anyOf"] if isinstance(branch, dict)]
            if any(error is None for error in errors):
                return None
            return errors[0] if errors else f"{path} does not match anyOf"
        if "oneOf" in node:
            matches = sum(check(item, branch, path) is None for branch in node["oneOf"] if isinstance(branch, dict))
            return None if matches == 1 else f"{path} does not match oneOf"
        if item is None:
            allowed = node.get("type")
            if allowed == "null" or isinstance(allowed, list) and "null" in allowed:
                return None
            return f"{path} must not be null"

        expected = node.get("type")
        if isinstance(expected, list):
            expected = [value for value in expected if value != "null"]
            if not any(_matches_type(item, value) for value in expected):
                return f"{path} has invalid type; expected one of {expected}"
        elif isinstance(expected, str) and not _matches_type(item, expected):
            return f"{path} has invalid type; expected {expected}"

        if "enum" in node and item not in node["enum"]:
            return f"{path} is not an allowed enum value"
        if isinstance(item, dict):
            required = node.get("required") or []
            for key in required:
                if key not in item:
                    return f"{path}.{key} is required"
            properties = node.get("properties") or {}
            for key, child in properties.items():
                if key in item and isinstance(child, dict):
                    error = check(item[key], child, f"{path}.{key}")
                    if error:
                        return error
            if node.get("additionalProperties") is False:
                extras = set(item) - set(properties)
                if extras:
                    return f"{path} contains unexpected fields: {sorted(extras)}"
        if isinstance(item, list) and isinstance(node.get("items"), dict):
            for index, child_value in enumerate(item):
                error = check(child_value, node["items"], f"{path}[{index}]")
                if error:
                    return error
        return None

    def _matches_type(item: Any, expected_type: str) -> bool:
        return {
            "object": isinstance(item, dict),
            "array": isinstance(item, list),
            "string": isinstance(item, str),
            "boolean": isinstance(item, bool),
            "integer": isinstance(item, int) and not isinstance(item, bool),
            "number": isinstance(item, (int, float)) and not isinstance(item, bool),
            "null": item is None,
        }.get(expected_type, True)

    return check(value, schema, "$" )


def normalize_tool_result(tool_name: str, raw: Any) -> ToolResult:
    """Convert legacy tool returns into the normalized contract."""
    if isinstance(raw, ToolResult):
        if raw.tool == tool_name:
            return raw
        return raw.model_copy(update={"tool": tool_name})

    if isinstance(raw, str):
        match = re.match(r"^\[(?P<code>[A-Z_]+)(?::\s*[^\]]+)?\]\s*(?P<message>.*)$", raw.strip(), re.DOTALL)
        if match and match.group("code") in {
            "TOOL_FAILED", "TOOL_NOT_AVAILABLE", "TOOL_NOT_FOUND", "TOOL_DENIED",
            "TOOL_APPROVAL_DENIED", "TOOL_PERMISSION_DENIED", "GUARDRAIL_BLOCKED",
            "IDEMPOTENCY_CONFLICT", "TOOL_RESULT_INVALID",
        }:
            code = match.group("code")
            return ToolResult(
                success=False,
                status=("blocked" if code == "GUARDRAIL_BLOCKED" else "completed_with_invalid_output" if code == "TOOL_RESULT_INVALID" else "failed"),
                tool=tool_name,
                message=raw,
                error_code="OUTPUT_SCHEMA_INVALID_AFTER_EXECUTION" if code == "TOOL_RESULT_INVALID" else code,
                retryable=code in {"TOOL_FAILED"},
            )
        return ToolResult(success=True, status="completed", tool=tool_name, data=raw, message=raw)

    if isinstance(raw, dict):
        # Tools may already return a compatible result without importing this
        # module.  Only accept the contract when the required fields are clear.
        if "success" in raw or "status" in raw or "error_code" in raw:
            success = bool(raw.get("success", str(raw.get("status", "")).lower() not in {"error", "failed", "failure"}))
            status = str(raw.get("status") or ("completed" if success else "failed"))
            message = str(raw.get("message") or raw.get("error") or "")
            data = raw.get("data", raw if success else None)
            return ToolResult(
                success=success,
                status=status,
                tool=tool_name,
                data=data,
                message=message,
                error_code=str(raw["error_code"]) if raw.get("error_code") is not None else None,
                retryable=bool(raw.get("retryable", False)),
                suggested_fallback=raw.get("suggested_fallback"),
                verified=raw.get("verified"),
            )
        return ToolResult(success=True, status="completed", tool=tool_name, data=raw, message="Tool completed")

    if isinstance(raw, list):
        return ToolResult(success=True, status="completed", tool=tool_name, data=raw, message="Tool completed")

    return ToolResult(success=True, status="completed", tool=tool_name, data=raw, message=str(raw))


def failure_result(
    tool_name: str,
    *,
    status: str,
    message: str,
    error_code: str,
    retryable: bool = False,
    suggested_fallback: Optional[str] = None,
    legacy_prefix: Optional[str] = None,
) -> ToolResult:
    """Build a consistent model-visible failure result."""
    result = ToolResult(
        success=False,
        status=status,
        tool=tool_name,
        message=message,
        error_code=error_code,
        retryable=retryable,
        suggested_fallback=suggested_fallback,
    )
    if legacy_prefix:
        result.message = f"{legacy_prefix} {message}".strip()
    return result
