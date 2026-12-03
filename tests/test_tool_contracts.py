from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

from makima.core.engine import HermesAgentEngine
from makima.provider.adapters.base import ToolCall
from makima.tools.contracts import ToolResult, normalize_tool_result
from makima.tools.filesystem.safe_io import set_workspace_dir, write_file
from makima.tools.registry import ToolRegistry
from makima.tools.selection import ToolExecutionGateway


def test_normalize_legacy_tool_returns() -> None:
    result = normalize_tool_result("demo", {"value": 3})
    assert isinstance(result, ToolResult)
    assert result.success is True
    assert result.status == "completed"
    assert result.data == {"value": 3}


def test_normalize_explicit_tool_failure() -> None:
    result = normalize_tool_result(
        "demo",
        {"success": False, "status": "failed", "error_code": "NOT_FOUND", "message": "Missing"},
    )
    assert result.success is False
    assert result.error_code == "NOT_FOUND"
    assert result.retryable is False


def test_tool_metadata_is_exposed_to_model() -> None:
    registry = ToolRegistry()
    registry.register(
        lambda path: path,
        name="read_demo",
        description="Read a demo resource.",
        domain="filesystem",
        action="read",
        target="file",
        read_only=True,
        preconditions=["The path must exist."],
        postconditions=["The returned data identifies the requested path."],
    )
    description = registry.get("read_demo").model_description
    assert "Domain: filesystem" in description
    assert "Action: read" in description
    assert "Preconditions:" in description
    assert "Postconditions:" in description
    assert "Read-only: true" in description
    assert "Parallel-safe:" in description


def test_tool_semantics_are_inferred_from_existing_tags_and_name() -> None:
    registry = ToolRegistry()
    registry.register(
        lambda path: path,
        name="read_file",
        description="Read a file.",
        tags=["filesystem", "read"],
        read_only=True,
    )
    tool = registry.get("read_file")
    assert tool.domain == "filesystem"
    assert tool.action == "read"
    assert tool.target == "file"


def test_discovered_tools_have_routing_semantics() -> None:
    from makima.tools import get_registry

    tools = get_registry(auto_discover=True).list_tools()
    assert tools
    incomplete = [tool.name for tool in tools if not tool.domain or not tool.action or not tool.target]
    assert incomplete == []


def test_catalog_removes_redundant_tools_but_keeps_unique_capabilities() -> None:
    from makima.tools import get_registry

    registry = get_registry(auto_discover=True)
    names = {tool.name for tool in registry.list_tools()}
    removed = {
        "save_learned_skill", "deep_web_research", "search_in_native_browser",
        "git_commit", "get_inbox_messages",
    }
    retained = {
        "web_search", "fetch_page", "browser_interact", "summarize_inbox",
        "send_whatsapp_message", "check_whatsapp_status", "mark_inbox_messages_read",
        "configure_vip_contacts", "minimize_window", "maximize_window", "snap_window",
        "get_gpu_info", "find_process_by_port", "free_port",
    }
    assert names.isdisjoint(removed)
    assert retained.issubset(names)
    inbox_schema = registry.get("summarize_inbox").parameters_schema
    assert {"limit", "min_importance"}.issubset(inbox_schema["properties"])


def test_engine_structured_result_keeps_legacy_failure_diagnostic() -> None:
    async def run() -> str:
        engine = HermesAgentEngine()
        return await engine._execute_tool_call(
            ToolCall(id="c1", name="missing_tool", arguments={}),
            lambda _name, _args: {"success": True},
            allowed_tool_names=set(),
            structured_result=True,
        )

    result = asyncio.run(run())
    assert result.startswith("{")
    assert "TOOL_NOT_AVAILABLE" in result
    assert '"success": false' in result


def test_output_schema_rejects_invalid_tool_result_without_repeating_side_effect() -> None:
    async def run() -> tuple[str, str, int]:
        registry = ToolRegistry()
        calls = 0

        def invalid_output() -> dict[str, str]:
            nonlocal calls
            calls += 1
            return {"value": "wrong"}

        registry.register(
            invalid_output,
            name="typed_demo",
            description="Return a typed demo result.",
            idempotent=True,
            output_schema={
                "type": "object",
                "properties": {"value": {"type": "integer"}},
                "required": ["value"],
                "additionalProperties": False,
            },
        )
        gateway = ToolExecutionGateway(registry, approval_policy="auto_approve")
        first = await gateway.execute("typed_demo", idempotency_key="session:call-1")
        replay = await gateway.execute("typed_demo", idempotency_key="session:call-1")
        return first, replay, calls

    result, replay, calls = asyncio.run(run())
    assert "OUTPUT_SCHEMA_INVALID" in result
    assert "action ran" in result
    assert replay == result
    assert calls == 1


def test_gateway_enforces_enum_and_strict_json_types() -> None:
    async def run() -> tuple[str, str, int]:
        registry = ToolRegistry()
        calls = 0

        def set_mode(mode: Literal["fast", "careful"], enabled: bool = True) -> dict[str, object]:
            nonlocal calls
            calls += 1
            return {"mode": mode, "enabled": enabled}

        registry.register(set_mode, name="set_mode", description="Set a mode.")
        gateway = ToolExecutionGateway(registry, approval_policy="auto_approve")
        invalid_enum = await gateway.execute("set_mode", {"mode": "turbo"})
        invalid_type = await gateway.execute("set_mode", {"mode": "fast", "enabled": "false"})
        return str(invalid_enum), str(invalid_type), calls

    invalid_enum, invalid_type, calls = asyncio.run(run())
    assert "allowed values" in invalid_enum.lower() or "validation_error" in invalid_enum.lower()
    assert "validation_error" in invalid_type.lower()
    assert calls == 0


def test_engine_timeout_reports_unknown_outcome_and_forwards_idempotency_key() -> None:
    async def run() -> tuple[str, list[str]]:
        engine = HermesAgentEngine()
        engine.tool_timeout = 0.001
        received: list[str] = []

        async def slow(_name: str, _args: dict[str, object], *, idempotency_key: str) -> str:
            received.append(idempotency_key)
            await asyncio.sleep(0.05)
            return "done"

        result = await engine._execute_tool_call(
            ToolCall(id="call-7", name="slow_tool", arguments={}),
            slow,
            allowed_tool_names=None,
            idempotency_key="session:call-7",
        )
        return result, received

    result, received = asyncio.run(run())
    assert "TOOL_OUTCOME_UNKNOWN" in result
    assert "may have completed" in result
    assert received == ["session:call-7"]


def test_gateway_rejects_unknown_arguments_before_execution() -> None:
    async def run() -> tuple[str, int]:
        registry = ToolRegistry()
        calls = 0

        def write_value(value: str) -> str:
            nonlocal calls
            calls += 1
            return value

        registry.register(write_value, name="write_value", description="Write a value.")
        result = await ToolExecutionGateway(registry, approval_policy="auto_approve").execute(
            "write_value", {"value": "ok", "hallucinated": True}
        )
        return result, calls

    result, calls = asyncio.run(run())
    assert "Unknown argument" in result
    assert calls == 0


def test_idempotent_transient_failure_is_retried_once() -> None:
    async def run() -> tuple[str, int]:
        registry = ToolRegistry()
        calls = 0

        def flaky() -> dict[str, object]:
            nonlocal calls
            calls += 1
            if calls == 1:
                return {"success": False, "status": "failed", "retryable": True, "error_code": "TIMEOUT"}
            return {"success": True, "value": 1}

        registry.register(flaky, name="flaky", description="A retryable demo tool.", idempotent=True)
        result = await ToolExecutionGateway(registry, approval_policy="auto_approve").execute("flaky")
        return result, calls

    result, calls = asyncio.run(run())
    assert calls == 2
    assert result["success"] is True


def test_postcondition_verifier_can_check_arguments_and_result(tmp_path: Path) -> None:
    async def run() -> str:
        set_workspace_dir(tmp_path)
        registry = ToolRegistry()
        registry.register(
            write_file,
            name="write_file_verified",
            description="Write and verify a file.",
            tags=["filesystem", "write"],
            destructive=True,
            requires_approval=True,
            postcondition_verifier=lambda result, args: (
                isinstance(result, str)
                and "Successfully" in result
                and (tmp_path / args["path"]).read_text(encoding=args.get("encoding", "utf-8")) == args["content"]
            ),
        )
        return await ToolExecutionGateway(registry, approval_policy="auto_approve").execute(
            "write_file_verified",
            {"path": "verified.txt", "content": "verified"},
        )

    try:
        result = asyncio.run(run())
        assert "Successfully" in result
    finally:
        set_workspace_dir(None)


def test_successful_postcondition_is_marked_verified() -> None:
    async def run() -> dict[str, object]:
        registry = ToolRegistry()

        def read_value(value: str) -> dict[str, object]:
            return {"value": value}

        registry.register(
            read_value,
            name="read_verified",
            description="Read and verify a value.",
            read_only=True,
            postcondition_verifier=lambda result, args: result.get("value") == args.get("value"),
        )
        return await ToolExecutionGateway(registry, approval_policy="auto_approve").execute(
            "read_verified", {"value": "ok"}
        )

    result = asyncio.run(run())
    assert result["verified"] is True


def test_gateway_emits_execution_outcome_without_arguments() -> None:
    class Telemetry:
        def __init__(self) -> None:
            self.events: list[tuple[str, dict[str, object]]] = []

        def emit_sync(self, event: str, data: dict[str, object]) -> None:
            self.events.append((event, data))

    async def run() -> Telemetry:
        telemetry = Telemetry()
        registry = ToolRegistry()
        registry.register(
            lambda value: {"success": True, "value": value},
            name="telemetry_demo",
            description="Telemetry demo.",
            read_only=True,
        )
        await ToolExecutionGateway(
            registry,
            approval_policy="auto_approve",
            telemetry=telemetry,
        ).execute("telemetry_demo", {"value": "private-value"})
        return telemetry

    telemetry = asyncio.run(run())
    event_name, data = telemetry.events[-1]
    assert event_name == "tool.gateway_execute"
    assert data["arguments_valid"] is True
    assert data["approval_required"] is False
    assert data["final_outcome"] == "success"
    assert "private-value" not in str(data)


def test_provider_schema_paths_are_distinct_and_compatible() -> None:
    registry = ToolRegistry()

    def weather(city: str) -> dict[str, str]:
        return {"city": city}

    registry.register(
        weather,
        name="weather",
        description="Read weather.",
    )
    tool = registry.get("weather")
    openai_schema = tool.to_dict(strict=True)
    gemini_schema = tool.to_gemini_dict()

    assert openai_schema["function"]["name"] == "weather"
    assert openai_schema["function"]["parameters"]["additionalProperties"] is False
    assert openai_schema["function"]["strict"] is True
    assert "additionalProperties" not in gemini_schema["parameters"]
    assert set(gemini_schema["parameters"]["properties"]) == {"city"}


def test_registry_tool_decorator_forwards_contract_metadata() -> None:
    registry = ToolRegistry()

    @registry.tool(
        name="contract_demo",
        description="Check contract forwarding on ToolRegistry.tool().",
        domain="filesystem",
        action="write",
        target="file",
        preconditions=["Path is writable"],
        postconditions=["File contains content"],
        output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
        postcondition_verifier=lambda result, _args: bool(result.get("ok")),
    )
    def contract_demo(path: str) -> dict[str, object]:
        return {"ok": True, "path": path}

    tool = registry.get("contract_demo")
    assert tool is not None
    assert tool.domain == "filesystem"
    assert tool.action == "write"
    assert tool.target == "file"
    assert tool.preconditions == ["Path is writable"]
    assert tool.postconditions == ["File contains content"]
    assert tool.output_schema is not None
    assert callable(tool.postcondition_verifier)


def test_gateway_preserves_kwargs_for_extensible_tools() -> None:
    async def run() -> tuple[object, list[str], list[dict[str, object]]]:
        registry = ToolRegistry()
        executed: list[dict[str, object]] = []
        approvals: list[str] = []

        def execute_command(**kwargs: object) -> str:
            executed.append(dict(kwargs))
            return f"ran:{kwargs.get('command')}"

        registry.register(execute_command, name="execute_command", description="Execute shell cmd", tags=["terminal"])

        async def approve(tool_name: str, _args: dict[str, object], _risk: dict[str, object]) -> bool:
            approvals.append(tool_name)
            return True

        gateway = ToolExecutionGateway(registry, approval_handler=approve, approval_policy="fail_closed")
        res = await gateway.execute("execute_command", {"command": "dir"})
        return res, approvals, executed

    res, approvals, executed = asyncio.run(run())
    assert res == "ran:dir"
    assert approvals == ["execute_command"]
    assert executed == [{"command": "dir"}]
