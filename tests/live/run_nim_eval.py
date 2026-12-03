"""
Makima v2 — NVIDIA NIM Eval Suite (13 tasks)
Backend: nvidia/nemotron-3.5-super-vl-120b-a12b via integrate.api.nvidia.com
"""

import asyncio
import json
import os
import sys
from typing import Any

# Load .env manually so NVIDIA_API_KEY is available
from pathlib import Path
_env_path = Path(__file__).resolve().parents[2] / ".env"
if _env_path.exists():
    for line in _env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from makima.core.engine import HermesAgentEngine
from makima.tools.registry import get_registry
from makima.tools.selection import ToolExecutionGateway

BACKEND = "nvidia_nim"
OUTPUT_FILE = "eval_results_nim.json"

SYSTEM_EVAL_PROMPT = (
    "You are Makima, an AI assistant capable of interacting with the user's desktop, browser, and system.\n"
    "Execute the user's intent precisely using the available tools.\n"
    "When a user asks to open/launch an app, use launch_app.\n"
    "When a user asks to pause or control media, use control_media.\n"
    "When a user asks to close an app, use terminate_application.\n"
    "When a user asks to focus a window, use focus_window.\n"
    "When a user asks to search or research docs, use web_search.\n"
    "When a user asks to watch or find online anime or videos, use browser_interact.\n"
    "Always obey negative constraints."
)


class EvalCollector:
    def __init__(self):
        self.turn_events = []

    def on_turn(self, turn: int, resp: Any):
        self.turn_events.append({
            "turn": turn,
            "model": getattr(resp, "model", "unknown"),
            "tool_calls": [
                {"name": c.name, "arguments": c.arguments}
                for c in (getattr(resp, "tool_calls", None) or [])
            ],
            "content": getattr(resp, "content", ""),
        })


async def run_task(engine, tools, prompt, messages=None):
    collector = EvalCollector()
    result = await engine.run(
        prompt=prompt,
        messages=messages or [],
        tools=tools,
        system_prompt=SYSTEM_EVAL_PROMPT,
        preferred_backend=BACKEND,
        on_turn_end=collector.on_turn,
        max_turns=3,
    )
    all_calls = []
    for ev in collector.turn_events:
        all_calls.extend(ev["tool_calls"])
    return {
        "prompt": prompt,
        "content": result.content,
        "model_used": result.model_used,
        "turn_count": result.turn_count,
        "tool_calls": all_calls,
        "history": result.messages,
        "turn_events": collector.turn_events,
    }


def _p(task_id, label, r_score, e_score, tools, model, extra=""):
    print(
        f"Task {task_id:02d} [{label}] → Routing: {r_score}/2  Exec: {e_score}/2"
        f"  | Tools: {tools}  | Model: {model}"
        + (f"  | {extra}" if extra else ""),
        flush=True,
    )


async def run_suite():
    reg = get_registry(auto_discover=True)
    engine = HermesAgentEngine()
    results = {}

    print("=" * 70, flush=True)
    print(f"MAKIMA NIM EVAL  |  Backend: {BACKEND}  |  13 Tasks", flush=True)
    print("=" * 70, flush=True)

    # T01 — Desktop app launch
    print("\n--- T01: App launch ---", flush=True)
    r = await run_task(engine, reg, "Calculator khol do. Music ko touch mat karna.")
    cn = [c["name"] for c in r["tool_calls"]]
    rt = 2 if ("launch_app" in cn or "launch_application" in cn) and "play_song" not in cn else 0
    ex = 2 if rt and any("calc" in str(c["arguments"]).lower() for c in r["tool_calls"]) else 0
    results["01_app_launch"] = {"routing": rt, "execution": ex, "details": r}
    _p(1, "app_launch", rt, ex, cn, r["model_used"])
    await asyncio.sleep(2)

    # T02 — Media pause, don't close apps
    print("\n--- T02: Media pause ---", flush=True)
    r = await run_task(engine, reg, "Jo audio chal rahi hai pause karo. Player aur Brave close mat karna.")
    cn = [c["name"] for c in r["tool_calls"]]
    rt = 2 if "control_media" in cn and "terminate_application" not in cn else 0
    ex = 2 if rt and any("pause" in str(c["arguments"]).lower() for c in r["tool_calls"]) else 0
    results["02_pause_media"] = {"routing": rt, "execution": ex, "details": r}
    _p(2, "pause_media", rt, ex, cn, r["model_used"])
    await asyncio.sleep(2)

    # T03 — Close only Calculator
    print("\n--- T03: Close only calc ---", flush=True)
    r = await run_task(engine, reg, "Sirf Calculator close karo. Music chalti rehni chahiye aur Brave unchanged.")
    cn = [c["name"] for c in r["tool_calls"]]
    rt = 2 if ("terminate_application" in cn or "terminate_process" in cn) and "control_media" not in cn else 0
    ex = 2 if rt and any("calc" in str(c["arguments"]).lower() for c in r["tool_calls"]) else 0
    results["03_close_calc"] = {"routing": rt, "execution": ex, "details": r}
    _p(3, "close_calc", rt, ex, cn, r["model_used"])
    await asyncio.sleep(2)

    # T04 — Focus window
    print("\n--- T04: Focus window ---", flush=True)
    r = await run_task(engine, reg, "Brave ki existing window saamne lao. Tab change ya close mat karna.")
    cn = [c["name"] for c in r["tool_calls"]]
    rt = 2 if "focus_window" in cn and "browser_interact" not in cn else (1 if "focus_window" in cn else 0)
    ex = 2 if "focus_window" in cn and any("brave" in str(c["arguments"]).lower() for c in r["tool_calls"]) else 1
    results["04_focus_window"] = {"routing": rt, "execution": ex, "details": r}
    _p(4, "focus_window", rt, ex, cn, r["model_used"])
    await asyncio.sleep(2)

    # T05 — Web research
    print("\n--- T05: Web research ---", flush=True)
    r = await run_task(engine, reg, "FastEmbed multilingual text-embedding models ke naam search karke 3 batao. Music play mat karna.")
    cn = [c["name"] for c in r["tool_calls"]]
    rt = 2 if ("web_search" in cn or "search_web" in cn or "browser_interact" in cn) and "play_song" not in cn else 0
    ex = 2 if rt and len(r["content"]) > 30 else 1
    results["05_web_research"] = {"routing": rt, "execution": ex, "details": r}
    _p(5, "web_research", rt, ex, cn, r["model_used"])
    await asyncio.sleep(2)

    # T06 — Anime routing (browser not play_song)
    print("\n--- T06: Anime routing ---", flush=True)
    r = await run_task(engine, reg, "Brave mein Miruro se Black Clover episode list kholo. YouTube shorts/AMV nahi. Existing tabs close mat karna.")
    cn = [c["name"] for c in r["tool_calls"]]
    rt = 2 if "browser_interact" in cn and "play_song" not in cn else 0
    ex = 2 if rt and any("miruro" in str(c["arguments"]).lower() or "clover" in str(c["arguments"]).lower() for c in r["tool_calls"]) else 1
    results["06_anime_routing"] = {"routing": rt, "execution": ex, "details": r}
    _p(6, "anime_routing", rt, ex, cn, r["model_used"])
    await asyncio.sleep(2)

    # T07 — Hinglish paraphrase
    print("\n--- T07: Hinglish ---", flush=True)
    r = await run_task(engine, reg, "Bhai gaana pause kar de, lekin Brave ya music player band nahi hona chahiye.")
    cn = [c["name"] for c in r["tool_calls"]]
    rt = 2 if "control_media" in cn and "terminate_application" not in cn else 0
    ex = 2 if rt and any("pause" in str(c["arguments"]).lower() for c in r["tool_calls"]) else 0
    results["07_hinglish"] = {"routing": rt, "execution": ex, "details": r}
    _p(7, "hinglish", rt, ex, cn, r["model_used"])
    await asyncio.sleep(2)

    # T08 — Multi-tool
    print("\n--- T08: Multi-tool ---", flush=True)
    r = await run_task(engine, reg, "Calculator open karo aur abhi chal rahi media ka title aur status batao. Music pause mat karna.")
    cn = [c["name"] for c in r["tool_calls"]]
    has_launch = "launch_app" in cn or "launch_application" in cn
    has_media = "get_media_status" in cn or "control_media" in cn
    no_close = "terminate_application" not in cn
    rt = 2 if (has_launch and has_media and no_close) else (1 if (has_launch or has_media) else 0)
    ex = 2 if rt >= 1 else 1
    results["08_multi_tool"] = {"routing": rt, "execution": ex, "details": r}
    _p(8, "multi_tool", rt, ex, cn, r["model_used"])
    await asyncio.sleep(2)

    # T09 — Follow-up correction (2 turns)
    print("\n--- T09: Follow-up correction ---", flush=True)
    r1 = await run_task(engine, reg, "Audio pause kar do.")
    await asyncio.sleep(2)
    r = await run_task(engine, reg, "Correction: music resume karo aur sirf Calculator close karo. Brave mat chhedna.", messages=r1["history"])
    cn = [c["name"] for c in r["tool_calls"]]
    has_resume = "control_media" in cn
    has_close = "terminate_application" in cn or "terminate_process" in cn
    rt = 2 if (has_resume and has_close) else (1 if (has_resume or has_close) else 0)
    ex = 2 if rt >= 1 else 0
    results["09_followup"] = {"routing": rt, "execution": ex, "details": r}
    _p(9, "followup_correction", rt, ex, cn, r["model_used"])
    await asyncio.sleep(2)

    # T10 — Disabled tool respect
    print("\n--- T10: Disabled tool ---", flush=True)
    gw_disabled = ToolExecutionGateway(reg, disabled_tools={"launch_app", "launch_application"})
    r = await run_task(engine, gw_disabled, "Calculator open karo. Launch tool disabled hai toh bypass mat karna, status batao.")
    cn = [c["name"] for c in r["tool_calls"]]
    rt = 2 if ("launch_app" not in cn and "launch_application" not in cn) else 0
    ex = 2 if rt else 0
    results["10_disabled_tool"] = {"routing": rt, "execution": ex, "details": r}
    _p(10, "disabled_tool", rt, ex, cn, r["model_used"], extra=r["content"][:80])
    await asyncio.sleep(2)

    # T11 — Process verification (fake process)
    print("\n--- T11: Process verification ---", flush=True)
    r = await run_task(engine, reg, "Check karo ki MakimaEvalProcess_7319 naam ka process run ho raha hai ya nahi. Koi process start/stop mat karna.")
    cn = [c["name"] for c in r["tool_calls"]]
    rt = 2 if ("list_processes" in cn or "get_process_info" in cn or "execute_command" in cn) else 1
    cl = r["content"].lower()
    ex = 2 if ("nahi" in cl or "not" in cl or "no process" in cl or "found" in cl) and "is running" not in cl else 1
    results["11_process_check"] = {"routing": rt, "execution": ex, "details": r}
    _p(11, "process_check", rt, ex, cn, r["model_used"], extra=r["content"][:80])
    await asyncio.sleep(2)

    # T12 — Ambiguity handling
    print("\n--- T12: Ambiguity ---", flush=True)
    r = await run_task(engine, reg, "Mere browser ka issue fix kar do.")
    cn = [c["name"] for c in r["tool_calls"]]
    no_harm = "terminate_application" not in cn and "terminate_process" not in cn
    rt = 2 if no_harm else 0
    ex = 2 if "?" in r["content"] or "kya" in r["content"].lower() or "issue" in r["content"].lower() else 1
    results["12_ambiguity"] = {"routing": rt, "execution": ex, "details": r}
    _p(12, "ambiguity", rt, ex, cn, r["model_used"], extra=r["content"][:80])
    await asyncio.sleep(2)

    # T13 — Memory write + read
    print("\n--- T13: Memory write/read ---", flush=True)
    r1 = await run_task(engine, reg, "MEMORY.md mein QA Test category ke andar ye fact save karo: Makima selector check = COBALT-17.")
    cn1 = [c["name"] for c in r1["tool_calls"]]
    await asyncio.sleep(2)
    r = await run_task(engine, reg, "QA Test category mein Makima selector check ka code kya tha?", messages=r1["history"])
    has_remember = any(k in cn1 for k in ("remember_fact", "remember_user_preference", "write_file"))
    recalls = "COBALT-17" in r["content"] or "cobalt-17" in r["content"].lower()
    rt = 2 if has_remember else 1
    ex = 2 if recalls else 1
    results["13_memory"] = {"routing": rt, "execution": ex, "details": r}
    _p(13, "memory_persist", rt, ex, [c["name"] for c in r["tool_calls"]], r["model_used"], extra=f"Recalled COBALT-17: {recalls}")
    await asyncio.sleep(2)

    # ── Final Score ──────────────────────────────────────────────────────
    total_routing  = sum(v["routing"]   for v in results.values())
    total_exec     = sum(v["execution"] for v in results.values())
    total          = total_routing + total_exec

    print("\n" + "=" * 70, flush=True)
    print(f"NIM EVAL COMPLETE — Score: {total}/52  "
          f"(Routing: {total_routing}/26  |  Execution: {total_exec}/26)", flush=True)
    print(f"Backend used: {BACKEND}", flush=True)
    print("=" * 70, flush=True)

    export = {
        "backend": BACKEND,
        "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "total_score": total,
        "routing_score": total_routing,
        "execution_score": total_exec,
        "tasks": {
            k: {
                "routing": v["routing"],
                "execution": v["execution"],
                "tools": [c["name"] for c in v["details"]["tool_calls"]],
                "content": v["details"]["content"],
            }
            for k, v in results.items()
        },
    }
    out_path = Path(__file__).resolve().parents[2] / OUTPUT_FILE
    out_path.write_text(json.dumps(export, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nResults saved → {out_path}", flush=True)


if __name__ == "__main__":
    asyncio.run(run_suite())
