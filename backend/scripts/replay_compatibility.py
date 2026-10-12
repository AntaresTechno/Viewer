"""Offline contract replay from immutable rules/responses; never contacts a source."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIXTURE = ROOT / "tests/fixtures/compatibility-replay.json"
CATEGORIES = (
    "network",
    "http",
    "verification_limit",
    "upstream_data",
    "legal_empty",
    "engine_difference",
    "unconfirmed_difference",
    "compatible",
)


def replay(case):
    from app.legado_rule.analyze_rule import AnalyzeRule
    from app.legado_rule.analyze_url import AnalyzeUrl

    if case["kind"] == "url":
        spec = AnalyzeUrl(
            case["rule"],
            source=case["source"],
            key=case.get("key"),
            page=case.get("page"),
            base_url=case.get("base_url", ""),
        ).spec()
        actual = {name: getattr(spec, name) for name in case["expected"]}
        if "headers" in actual:
            actual["headers"] = {
                name: actual["headers"].get(name)
                for name in case["expected"]["headers"]
            }
    else:
        analyzer = AnalyzeRule(
            source=case["source"],
            base_url=case.get("base_url", "https://replay.invalid/"),
        )
        analyzer.set_content(case["response"])
        actual = (
            analyzer.get_string_list if case["kind"] == "list" else analyzer.get_string
        )(case["rule"])
    matched = actual == case["expected"]
    # A mismatch is confirmed only for fixtures with reviewed upstream evidence.
    category = (
        ("legal_empty" if actual in ("", [], None) else "compatible")
        if matched
        else (
            "engine_difference"
            if case.get("confirmed_contract")
            else "unconfirmed_difference"
        )
    )
    return {
        "id": case["id"],
        "passed": matched,
        "category": category,
        "actual": actual,
        "expected": case["expected"],
    }


def report():
    from app.legado_rule import source_state

    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    results = []
    with (
        TemporaryDirectory(prefix="viewer-replay-") as temporary,
        patch.object(source_state, "_STATE_PATH", Path(temporary) / "state.json"),
        patch(
            "httpx.Client.send",
            side_effect=AssertionError("Offline replay forbids HTTP"),
        ),
        patch(
            "httpx.AsyncClient.send",
            side_effect=AssertionError("Offline replay forbids HTTP"),
        ),
    ):
        for case in dataset["cases"]:
            try:
                results.append(replay(case))
            except Exception as exc:
                results.append(
                    {
                        "id": case["id"],
                        "passed": False,
                        "category": "unconfirmed_difference",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
    counts = Counter(item["category"] for item in results)
    return {
        "fixture_sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
        "scope": "frozen local regressions, no live network or original Android runtime",
        "categories": {key: counts[key] for key in CATEGORIES},
        "results": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = report()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if all(row["passed"] for row in result["results"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
