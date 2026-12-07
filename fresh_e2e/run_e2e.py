"""Standalone opaque-box E2E test runner for `fresh_e2e/`.

Usage:
    python fresh_e2e/run_e2e.py --tier [1|2|3|4|all] [--feature F1..F15] [--allow-pending] [--report-json <path>]

Zero dependency on root `conftest.py`, `tests/`, `tests_fresh/`, or `benchmarks/`.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import inspect
import json
import sys
import time
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Prevent double-module registration when invoked directly as `python fresh_e2e/run_e2e.py`
if __name__ == "__main__" and "fresh_e2e.run_e2e" not in sys.modules:
    sys.modules["fresh_e2e.run_e2e"] = sys.modules[__name__]

from fresh_e2e.harness import assert_no_makima_home_writes, snapshot_makima_home


@dataclass
class E2ETestMeta:
    id: str
    feature: str
    tier: int
    status_gate: str  # "RUNNABLE_NOW" | "AWAITING_M1" .. "AWAITING_M5"
    description: str
    features: List[str] = field(default_factory=list)
    fn: Optional[Callable[[], Any]] = field(default=None, repr=False)


_REGISTERED_TESTS: List[E2ETestMeta] = []


def e2e_test(
    *,
    id: str,
    feature: str,
    tier: int,
    status_gate: str = "RUNNABLE_NOW",
    description: str = "",
    features: Optional[Sequence[str]] = None,
) -> Callable[[Callable[[], Any]], Callable[[], Any]]:
    """Register an opaque-box E2E test case with tier/feature/milestone metadata."""

    def _decorator(fn: Callable[[], Any]) -> Callable[[], Any]:
        feat_list = list(features) if features else [feature]
        meta = E2ETestMeta(
            id=id,
            feature=feature,
            tier=tier,
            status_gate=status_gate,
            description=description or (fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else id,
            features=feat_list,
            fn=fn,
        )
        setattr(fn, "_e2e_meta", meta)
        # Avoid duplicate registration on module reload
        existing_ids = {t.id for t in _REGISTERED_TESTS}
        if id not in existing_ids:
            _REGISTERED_TESTS.append(meta)
        return fn

    return _decorator


def _load_tier_modules() -> None:
    for mod_name in (
        "fresh_e2e.test_tier1_features",
        "fresh_e2e.test_tier2_boundaries",
        "fresh_e2e.test_tier3_combinations",
        "fresh_e2e.test_tier4_playwright",
    ):
        importlib.import_module(mod_name)


def _is_harness_defect(exc: BaseException) -> bool:
    return isinstance(exc, (SyntaxError, IndentationError, NameError, UnboundLocalError))


def _print_coverage_matrix(tests: Sequence[E2ETestMeta]) -> Dict[str, Dict[int, int]]:
    matrix: Dict[str, Dict[int, int]] = {
        f"F{i}": {1: 0, 2: 0, 3: 0, 4: 0} for i in range(1, 16)
    }
    for meta in tests:
        for feat in meta.features:
            if feat in matrix and meta.tier in matrix[feat]:
                matrix[feat][meta.tier] += 1

    print("\n=== Per-Feature Coverage Matrix (F1..F15) ===")
    print(f"{'Feature':<8} | {'Tier 1':>6} | {'Tier 2':>6} | {'Tier 3':>6} | {'Tier 4':>6}")
    print("-" * 44)
    for i in range(1, 16):
        f_key = f"F{i}"
        row = matrix[f_key]
        print(f"{f_key:<8} | {row[1]:>6} | {row[2]:>6} | {row[3]:>6} | {row[4]:>6}")
    t1_total = sum(1 for t in tests if t.tier == 1)
    t2_total = sum(1 for t in tests if t.tier == 2)
    t3_total = sum(1 for t in tests if t.tier == 3)
    t4_total = sum(1 for t in tests if t.tier == 4)
    print("-" * 44)
    print(f"{'TOTAL':<8} | {t1_total:>6} | {t2_total:>6} | {t3_total:>6} | {t4_total:>6}")
    return matrix


def run_suite(
    *,
    tier: str = "all",
    feature_filter: Optional[Sequence[str]] = None,
    allow_pending: bool = False,
    only_id: Optional[str] = None,
    report_json: Optional[Path] = None,
) -> int:
    _load_tier_modules()
    all_tests = list(_REGISTERED_TESTS)
    matrix = _print_coverage_matrix(all_tests)

    selected: List[E2ETestMeta] = []
    target_tier = None if tier == "all" else int(tier)
    feat_set = {f.strip().upper() for f in (feature_filter or []) if f.strip()}

    for meta in all_tests:
        if target_tier is not None and meta.tier != target_tier:
            continue
        if feat_set and not (feat_set & {f.upper() for f in meta.features}):
            continue
        if only_id and meta.id != only_id:
            continue
        selected.append(meta)

    if not selected:
        print("No matching E2E tests selected.")
        return 1

    print(
        f"\nExecuting {len(selected)} test(s) "
        f"[tier={tier}, allow_pending={allow_pending}]...\n"
    )
    home_before = snapshot_makima_home()
    suite_start = time.monotonic()

    results: List[Dict[str, Any]] = []
    pass_count = 0
    fail_count = 0
    pending_counts: Dict[str, int] = {}

    for meta in selected:
        t0 = time.monotonic()
        status = "PASS"
        error_type = ""
        error_message = ""
        tb_text = ""

        try:
            assert meta.fn is not None
            if inspect.iscoroutinefunction(meta.fn):
                asyncio.run(meta.fn())
            else:
                meta.fn()
            pass_count += 1
        except BaseException as exc:
            error_type = type(exc).__name__
            error_message = str(exc)
            tb_text = traceback.format_exc()
            if (
                allow_pending
                and meta.status_gate.startswith("AWAITING_M")
                and not _is_harness_defect(exc)
            ):
                milestone = meta.status_gate.replace("AWAITING_", "")
                status = f"PENDING_{milestone}"
                pending_counts[status] = pending_counts.get(status, 0) + 1
            else:
                status = "FAIL"
                fail_count += 1

        duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
        tag = f"[{status}]"
        if status == "PASS":
            print(f"  {tag:<13} {meta.id:<10} (T{meta.tier}/{meta.feature}) {duration_ms:>8.1f} ms — {meta.description}")
        elif status.startswith("PENDING_"):
            short_msg = error_message.splitlines()[0][:140] if error_message else error_type
            print(f"  {tag:<13} {meta.id:<10} (T{meta.tier}/{meta.feature}) {duration_ms:>8.1f} ms — {short_msg}")
        else:
            print(f"  {tag:<13} {meta.id:<10} (T{meta.tier}/{meta.feature}, gate={meta.status_gate}) {duration_ms:>8.1f} ms")
            print(f"      {error_type}: {error_message}")
            for line in tb_text.strip().splitlines()[-6:]:
                print(f"      {line}")

        results.append(
            {
                "id": meta.id,
                "feature": meta.feature,
                "features": meta.features,
                "tier": meta.tier,
                "status_gate": meta.status_gate,
                "status": status,
                "duration_ms": duration_ms,
                "description": meta.description,
                "error_type": error_type,
                "error_message": error_message,
            }
        )

    isolation_error = ""
    try:
        assert_no_makima_home_writes(home_before)
        isolation_ok = True
    except AssertionError as exc:
        isolation_ok = False
        isolation_error = str(exc)
        fail_count += 1

    elapsed_s = round(time.monotonic() - suite_start, 2)
    total_pending = sum(pending_counts.values())

    print("\n=== E2E Execution Summary ===")
    print(f"  Total executed : {len(selected)}")
    print(f"  PASS           : {pass_count}")
    print(f"  PENDING (M1-M5): {total_pending} {pending_counts if pending_counts else ''}")
    print(f"  FAIL           : {fail_count}")
    print(f"  ~/.makima clean: {'YES' if isolation_ok else f'NO ({isolation_error})'}")
    print(f"  Elapsed        : {elapsed_s:.2f}s")

    if report_json is not None:
        report_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "tier": tier,
            "allow_pending": allow_pending,
            "total": len(selected),
            "pass": pass_count,
            "pending": total_pending,
            "pending_by_milestone": pending_counts,
            "fail": fail_count,
            "isolation_ok": isolation_ok,
            "isolation_error": isolation_error,
            "elapsed_s": elapsed_s,
            "coverage_matrix": matrix,
            "results": results,
        }
        report_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"  JSON report    : {report_json}")

    return 0 if (fail_count == 0 and isolation_ok) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Makima v2 Fresh Opaque-Box E2E Runner")
    parser.add_argument(
        "--tier",
        choices=["1", "2", "3", "4", "all"],
        default="all",
        help="Select tier to execute (default: all)",
    )
    parser.add_argument(
        "--feature",
        action="append",
        default=[],
        help="Filter by feature ID (e.g. --feature F1 --feature F8)",
    )
    parser.add_argument(
        "--only-id",
        default=None,
        help="Run a single test by exact case ID",
    )
    parser.add_argument(
        "--allow-pending",
        action="store_true",
        help="Report AWAITING_M# assertion failures as PENDING_M# while failing on RUNNABLE_NOW or harness bugs",
    )
    parser.add_argument(
        "--report-json",
        default=None,
        help="Optional path to write structured JSON report",
    )
    args = parser.parse_args()
    report_path = Path(args.report_json).resolve() if args.report_json else None
    return run_suite(
        tier=args.tier,
        feature_filter=args.feature,
        allow_pending=args.allow_pending,
        only_id=args.only_id,
        report_json=report_path,
    )


if __name__ == "__main__":
    raise SystemExit(main())
