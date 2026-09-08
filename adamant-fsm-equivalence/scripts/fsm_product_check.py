#!/usr/bin/env python3
"""
fsm_product_check.py - Product-state reachability check of an implementation against a
specification state machine. Zero mismatched output bits over every reachable pair is
equivalence for the finite machine; the visited pair count is the size of that argument.

Usage:
    python3 fsm_product_check.py --spec <spec.py> --model <model.py> [--max-pairs N] [--json out.json]
    python3 fsm_product_check.py --spec <spec.py> --exec "<driver command>" [--max-pairs N] [--json out.json]

Specification module contract: N_IN, N_OUT, STATES, RESET, next_state(s, x), output(s, x);
optional INPUT_NAMES and STATE_NAMES for reports.

Python model contract: reset() -> state; step(state, x) -> (y, next_state); any hashable state.

Executable driver contract (an Ada main built on the host, or any program): one command per
line on stdin, one answer per line on stdout:
    reset          -> <state_token>
    step <x>       -> <y> <state_token>
The token identifies the implementation's state (an enumeration or record image); the driver
keeps its own state between lines and the checker replays input traces from reset to reach
each pair, so the driver needs no random access to its state.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shlex
import subprocess
import sys
from pathlib import Path


def load(path: str):
    p = Path(path)
    spec = importlib.util.spec_from_file_location(p.stem, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PyModel:
    def __init__(self, mod):
        self.mod, self.state = mod, None

    def reset(self):
        self.state = self.mod.reset()
        return self.state

    def step(self, x: int):
        y, self.state = self.mod.step(self.state, x)
        return int(y), self.state


class ExecModel:
    def __init__(self, cmd: list[str]):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)

    def _ask(self, line: str) -> str:
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        out = self.p.stdout.readline()
        if not out:
            raise SystemExit(f"driver closed its output after {line!r}")
        return out.strip()

    def reset(self):
        return self._ask("reset")

    def step(self, x: int):
        ans = self._ask(f"step {x}").split(None, 1)
        return int(ans[0]), (ans[1] if len(ans) > 1 else "")

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()


def product_check(spec, model, max_pairs: int) -> dict:
    mask = (1 << spec.N_OUT) - 1
    start = (spec.RESET, model.reset())
    seen, queue = {start}, [(start, [])]
    mismatches, first, limit = 0, None, False
    while queue:
        (s, tok), trace = queue.pop(0)
        for x in range(1 << spec.N_IN):
            model.reset()
            for t in trace:
                model.step(t)
            y, tok2 = model.step(x)
            diff = bin((spec.output(s, x) ^ y) & mask).count("1")
            if diff and first is None:
                first = trace + [x]
            mismatches += diff
            pair = (spec.next_state(s, x), tok2)
            if pair not in seen:
                if len(seen) >= max_pairs:
                    limit = True
                    continue
                seen.add(pair)
                queue.append((pair, trace + [x]))
    return {"mismatched_output_bits": mismatches, "reachable_pairs": len(seen), "first_counterexample": first, "pair_limit_hit": limit}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--model")
    ap.add_argument("--exec", help="driver command line, quoted as one argument")
    ap.add_argument("--max-pairs", type=int, default=100_000)
    ap.add_argument("--json")
    a = ap.parse_args()
    if bool(a.model) == bool(a.exec):
        ap.error("give exactly one of --model or --exec")
    spec = load(a.spec)
    model = PyModel(load(a.model)) if a.model else ExecModel(shlex.split(a.exec))
    try:
        res = product_check(spec, model, a.max_pairs)
    finally:
        if isinstance(model, ExecModel):
            model.close()
    res.update({"spec": a.spec, "implementation": a.model or a.exec})
    names = getattr(spec, "INPUT_NAMES", None)
    verdict = ("EQUIVALENT" if res["mismatched_output_bits"] == 0 and not res["pair_limit_hit"]
               else "NOT EQUIVALENT" if res["mismatched_output_bits"] else "INCOMPLETE (pair limit)")
    print(f"{verdict}: {res['mismatched_output_bits']} mismatched output bits over {res['reachable_pairs']} reachable pairs")
    if res["first_counterexample"] is not None:
        cex = res["first_counterexample"]
        print("first counterexample (inputs from reset):", [f"{names[0]}={x}" for x in cex] if names and spec.N_IN == 1 else cex)
    if res["pair_limit_hit"]:
        print(f"pair limit {a.max_pairs} reached: abstract timers or counters in the driver, or raise --max-pairs")
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1))
    return 0 if verdict == "EQUIVALENT" else 1


if __name__ == "__main__":
    sys.exit(main())
