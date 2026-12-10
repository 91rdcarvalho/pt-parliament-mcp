"""Run the eval scenarios against the sample database through the MCP protocol.

    python evals/run_evals.py            # build sample DB, run all scenarios
    python evals/run_evals.py --json report.json

Each scenario's expected tool call is executed with an in-process MCP client and
its checks are verified. This validates the gold data and the tools end to end;
to score an LLM agent, compare its tool calls and answers with the same file.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml
from mcp import Client

from pt_parliament_mcp.ingest import build_database
from pt_parliament_mcp.server import create_server

HERE = Path(__file__).parent
SEG_RE = re.compile(r"^([^\[]*)(?:\[([^\]]+)\])?$")


@dataclass
class Outcome:
    id: str
    target: str
    passed: bool
    detail: str = ""


def resolve(obj: Any, path: str) -> Any:
    return _resolve(obj, [s for s in path.split(".") if s])


def _resolve(obj: Any, segs: list[str]) -> Any:
    if not segs:
        return obj
    name, idx = SEG_RE.match(segs[0]).groups()
    if name:
        obj = obj[name]
    rest = segs[1:]
    if idx is None:
        return _resolve(obj, rest)
    if idx == "*":
        return [_resolve(x, rest) for x in obj]
    if idx.lstrip("-").isdigit():
        return _resolve(obj[int(idx)], rest)
    match = next((x for x in obj if x.get(idx)), None)
    if match is None:
        raise KeyError(f"no item with truthy {idx!r}")
    return _resolve(match, rest)


def check(value: Any, spec: dict) -> str | None:
    """Return an error message, or None if the check passes."""
    if "equals" in spec and value != spec["equals"]:
        return f"expected {spec['equals']!r}, got {value!r}"
    if "approx" in spec and abs(value - spec["approx"]) > spec.get("tol", 1e-3):
        return f"expected ~{spec['approx']}, got {value}"
    if "min" in spec and value < spec["min"]:
        return f"expected >= {spec['min']}, got {value}"
    if "max" in spec and value > spec["max"]:
        return f"expected <= {spec['max']}, got {value}"
    if "contains" in spec and spec["contains"] not in value:
        return f"{spec['contains']!r} not in {value!r}"
    if "not_contains" in spec and spec["not_contains"] in value:
        return f"{spec['not_contains']!r} unexpectedly in {value!r}"
    if "contains_text" in spec and spec["contains_text"].lower() not in str(value).lower():
        return f"text {spec['contains_text']!r} not in {value!r}"
    if "all_equal" in spec and (not value or any(v != spec["all_equal"] for v in value)):
        return f"not all equal to {spec['all_equal']!r}: {value!r}"
    return None


async def run_scenarios(scenarios: list[dict], db_path: Path) -> list[Outcome]:
    outcomes = []
    async with Client(create_server(db_path)) as client:
        for sc in scenarios:
            target = sc.get("tool") or sc.get("resource")
            try:
                if "resource" in sc:
                    res = await client.read_resource(sc["resource"])
                    data = json.loads(res.contents[0].text)
                else:
                    res = await client.call_tool(sc["tool"], sc.get("args", {}))
                    if "expect_error" in sc:
                        text = res.content[0].text if res.content else ""
                        ok = res.is_error and sc["expect_error"] in text
                        outcomes.append(
                            Outcome(sc["id"], target, ok, "" if ok else f"expected error, got: {text[:120]}")
                        )
                        continue
                    if res.is_error:
                        outcomes.append(Outcome(sc["id"], target, False, res.content[0].text[:200]))
                        continue
                    data = res.structured_content
                errors = []
                for spec in sc.get("checks", []):
                    try:
                        err = check(resolve(data, spec["path"]), spec)
                    except (KeyError, IndexError, TypeError) as e:
                        err = f"path error: {e}"
                    if err:
                        errors.append(f"{spec['path']}: {err}")
                outcomes.append(Outcome(sc["id"], target, not errors, "; ".join(errors)))
            except Exception as e:  # noqa: BLE001
                outcomes.append(Outcome(sc["id"], target, False, f"{type(e).__name__}: {e}"))
    return outcomes


def build_sample_db(directory: Path) -> Path:
    db = directory / "sample.db"
    build_database(
        [HERE / "fixtures" / "sample_initiatives.json"], db, topics_csv=HERE / "fixtures" / "sample_topics.csv"
    )
    return db


def run(scenarios_path: Path = HERE / "scenarios.yaml") -> list[Outcome]:
    scenarios = yaml.safe_load(scenarios_path.read_text(encoding="utf-8"))["scenarios"]
    with tempfile.TemporaryDirectory() as tmp:
        return asyncio.run(run_scenarios(scenarios, build_sample_db(Path(tmp))))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenarios", type=Path, default=HERE / "scenarios.yaml")
    parser.add_argument("--json", type=Path, help="Write a JSON report here")
    args = parser.parse_args()
    logging.getLogger("mcp").setLevel(logging.CRITICAL)  # expected tool errors are checked, not logged

    outcomes = run(args.scenarios)
    width = max(len(o.id) for o in outcomes)
    for o in outcomes:
        print(f"{'PASS' if o.passed else 'FAIL'}  {o.id:<{width}}  {o.target:<20} {o.detail}")
    n_pass = sum(o.passed for o in outcomes)
    print(f"\n{n_pass}/{len(outcomes)} scenarios passed")
    if args.json:
        args.json.write_text(json.dumps([asdict(o) for o in outcomes], indent=2, ensure_ascii=False))
    sys.exit(0 if n_pass == len(outcomes) else 1)


if __name__ == "__main__":
    main()
