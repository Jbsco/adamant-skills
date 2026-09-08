#!/usr/bin/env python3
"""
transition_coverage.py - Which transitions of a specification machine a test run exercised.

Usage:
    python3 transition_coverage.py --spec <spec.py> --records <records.jsonl> [--json out.json]

Records are JSON lines with at least "state" and "input" (integers in the specification's
encoding). Optional "next" and "output" are checked against the specification and every
disagreement is reported. A unit test emits such lines with one Put_Line per step; a ground
tool exports them from telemetry. Coverage is counted over the specification's reachable
(state, input) transitions, so an implementation's extra states never count as covered.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path


def load(path: str):
    p = Path(path)
    spec = importlib.util.spec_from_file_location(p.stem, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def reachable_transitions(spec):
    seen, queue, trans = {spec.RESET}, [spec.RESET], set()
    while queue:
        s = queue.pop(0)
        for x in range(1 << spec.N_IN):
            trans.add((s, x))
            t = spec.next_state(s, x)
            if t not in seen:
                seen.add(t)
                queue.append(t)
    return seen, trans


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--records", required=True)
    ap.add_argument("--json")
    a = ap.parse_args()
    spec = load(a.spec)
    states, trans = reachable_transitions(spec)
    in_names = getattr(spec, "INPUT_NAMES", None)
    st_names = getattr(spec, "STATE_NAMES", None)
    hit, disagreements, n = set(), [], 0
    for line in Path(a.records).read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        n += 1
        key = (int(r["state"]), int(r["input"]))
        hit.add(key)
        if "next" in r and int(r["next"]) != spec.next_state(*key):
            disagreements.append({"record": n, "field": "next", "got": r["next"], "spec": spec.next_state(*key)})
        if "output" in r and int(r["output"]) != spec.output(*key):
            disagreements.append({"record": n, "field": "output", "got": r["output"], "spec": spec.output(*key)})
    missed = sorted(trans - hit)

    def name(s, x):
        sn = st_names[s] if st_names and s < len(st_names) else str(s)
        xn = f"{in_names[0]}={x}" if in_names and spec.N_IN == 1 else str(x)
        return f"({sn}, {xn})"
    print(f"{n} records; {len(hit & trans)} of {len(trans)} reachable transitions exercised over {len(states)} reachable states; "
          f"{len(disagreements)} disagreements with the specification")
    for s, x in missed:
        print("  never exercised:", name(s, x))
    for d in disagreements[:20]:
        print("  disagreement:", d)
    if a.json:
        Path(a.json).write_text(json.dumps({"records": n, "reachable_states": len(states), "reachable_transitions": len(trans),
                                            "exercised": len(hit & trans), "missed": missed, "disagreements": disagreements}, indent=1))
    return 0 if not missed and not disagreements else 1


if __name__ == "__main__":
    sys.exit(main())
