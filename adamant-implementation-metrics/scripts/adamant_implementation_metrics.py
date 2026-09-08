#!/usr/bin/env python3
"""
adamant_implementation_metrics.py - Size, image-delta, instruction-count and proof metrics
for Ada units, measured with the project's cross toolchain inside the project container.

Usage:
    python3 adamant_implementation_metrics.py sizes <dir> [<dir> ...] [--profile production|safe|o2]
    python3 adamant_implementation_metrics.py image <dir> [<dir> ...] [--profile production]
    python3 adamant_implementation_metrics.py compare <dir_a> <dir_b> [--profile production] [--json out.json]
    python3 adamant_implementation_metrics.py proof <dir>

Each <dir> holds one unit: its .ads and .adb plus every spec it depends on. For `image`
and `compare` the directory also holds main.adb (calls the unit on volatile inputs) and
baseline_main.adb (same declarations, a constant and one compare, no call).

The sources are streamed as a tar archive over `admt env exec` stdin to a fresh directory
under /tmp in the container; nothing in the mounted repositories is built or modified.
Pin the project first: `admt env use <project>`.

Environment (all optional):
    METRICS_TARGET        cross target prefix without the dash (default riscv32-elf)
    METRICS_RTS           runtime name or path (default: the embedded-* runtime beside the cross gcc)
    METRICS_ADAMANT_DIR   framework checkout inside the container (default /home/user/adamant)
    METRICS_COMMON_FLAGS  flags shared by every profile (default: the framework's target flags)
    METRICS_ADC           -gnatec configuration pragma switches (default: the framework's two files)
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import uuid
from pathlib import Path

TARGET = os.environ.get("METRICS_TARGET", "riscv32-elf")
RTS = os.environ.get("METRICS_RTS", "")
ADAMANT_DIR = os.environ.get("METRICS_ADAMANT_DIR", "/home/user/adamant")
ADC = os.environ.get("METRICS_ADC", f"-gnatec={ADAMANT_DIR}/redo/targets/configuration_pragmas/ravenscar.adc "
                     f"-gnatec={ADAMANT_DIR}/redo/targets/configuration_pragmas/sequential_elaboration.adc")
COMMON = os.environ.get("METRICS_COMMON_FLAGS", "-gnat2022 -gnatf -march=rv32imaf_zicsr -mabi=ilp32f -fno-tree-sra "
                        "-ffunction-sections -fdata-sections -fno-delete-null-pointer-checks")
PROFILES = {
    "production": "-Os -gnato -gnata -gnatn -gnatVdcf",   # the framework's bareboard production flags at the target's -Os
    "safe": "-Os -gnatp",                                 # the safe posture at the same -Os
    "o2": "-O2 -gnato -gnata -gnatn",
}
DISCOVER = ('RTS="{rts}"; if [ -z "$RTS" ]; then RTS=$(ls -d "$(dirname "$(dirname "$(command -v {t}-gcc)")")"/{t}/lib/gnat/embedded-* '
            '2>/dev/null | head -1); fi; echo "RTS|$RTS"; {t}-gcc --version | head -1 | sed "s/^/COMPILER|/"\n')


def unit_files(d: Path) -> dict[str, str]:
    files = {f.name: f.read_text() for f in sorted(d.iterdir()) if f.suffix in (".ads", ".adb", ".gpr")}
    if not files:
        sys.exit(f"{d}: no Ada sources")
    return files


def body_of(files: dict[str, str]) -> str:
    bodies = [f for f in files if f.endswith(".adb") and f not in ("main.adb", "baseline_main.adb")]
    if bodies:
        return bodies[0]
    return next(f for f in files if f.endswith(".ads"))


def run_in_container(units: dict[str, dict[str, str]], script: str, timeout: int = 1800) -> str:
    workdir = f"/tmp/adamant_metrics_{uuid.uuid4().hex[:8]}"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, files in units.items():
            for fname, text in files.items():
                data = text.encode()
                info = tarfile.TarInfo(f"u/{name}/{fname}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        data = script.replace("__WORKDIR__", workdir).encode()
        info = tarfile.TarInfo("measure.sh")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    cmd = ["admt", "env", "exec", f"rm -rf {workdir} && mkdir -p {workdir} && cd {workdir} && tar xz && bash measure.sh"]
    p = subprocess.run(cmd, input=buf.getvalue(), capture_output=True, timeout=timeout)
    if p.returncode != 0 and not p.stdout:
        sys.exit(f"admt env exec failed: {p.stderr.decode(errors='replace')[-800:]}")
    return p.stdout.decode(errors="replace")


def sizes(dirs: list[Path], profile: str) -> dict:
    units = {d.name: unit_files(d) for d in dirs}
    flags = PROFILES[profile]
    lines = ["#!/bin/bash", "cd __WORKDIR__", DISCOVER.format(rts=RTS, t=TARGET)]
    for name, files in units.items():
        body = body_of(files)
        lines.append(f'mkdir -p o/{name} && (cd o/{name} && {TARGET}-gcc -c --RTS=$RTS {COMMON} {flags} {ADC} -I__WORKDIR__/u/{name} '
                     f'__WORKDIR__/u/{name}/{body}) 2>o/{name}/err.txt </dev/null && {TARGET}-size -A o/{name}/*.o | '
                     f'awk -v n="{name}" \'$1 ~ /^\\./ {{print "SIZE|" n "|" $1 "|" $2}}\' || echo "FAIL|{name}|$(head -c 300 o/{name}/err.txt | tr \'\\n\' \' \')"')
    out = run_in_container(units, "\n".join(lines) + "\n")
    res = {n: {"text": 0, "rodata": 0, "error": ""} for n in units}
    meta = {"profile": profile, "flags": f"{COMMON} {flags}", "adc": ADC}
    for line in out.splitlines():
        parts = line.split("|")
        if parts[0] == "SIZE":
            _, n, sec, val = parts
            if sec.startswith(".text"):
                res[n]["text"] += int(val)
            elif sec.startswith((".rodata", ".srodata")):
                res[n]["rodata"] += int(val)
        elif parts[0] == "FAIL":
            res[parts[1]]["error"] = parts[2]
        elif parts[0] in ("RTS", "COMPILER"):
            meta[parts[0].lower()] = parts[1]
    for r in res.values():
        r["instructions"] = r["text"] // 4
    return {"meta": meta, "units": res}


def image(dirs: list[Path], profile: str) -> dict:
    units = {d.name: unit_files(d) for d in dirs}
    for n, files in units.items():
        if "main.adb" not in files or "baseline_main.adb" not in files:
            sys.exit(f"{n}: image deltas need main.adb and baseline_main.adb")
    flags = PROFILES[profile]
    sw = ", ".join(f'"{f}"' for f in (COMMON + " " + flags + " " + ADC).split())
    lines = ["#!/bin/bash", "cd __WORKDIR__", DISCOVER.format(rts=RTS, t=TARGET)]
    for name in units:
        for m in ("main", "baseline_main"):
            d = f"__WORKDIR__/l/{name}/{m}"
            gpr = (f'project P is\n   for Source_Dirs use ("__WORKDIR__/u/{name}");\n   for Object_Dir use "{d}/obj";\n   for Exec_Dir use "{d}";\n'
                   f'   for Main use ("{m}.adb");\n   for Target use "{TARGET}";\n   for Runtime ("Ada") use "$RTS";\n'
                   f'   package Compiler is\n      for Switches ("Ada") use ({sw});\n   end Compiler;\n'
                   f'   package Linker is\n      for Switches ("Ada") use ("-Wl,--gc-sections");\n   end Linker;\nend P;')
            lines.append(f"mkdir -p {d} && cat > {d}/p.gpr <<GPR\n{gpr}\nGPR")
            lines.append(f'if gprbuild -q -p -P {d}/p.gpr >{d}/out.txt 2>&1 </dev/null; then {TARGET}-size -A {d}/{m} | '
                         f'awk -v n="{name}" -v mm="{m}" \'$1 ~ /^\\.(text|rodata|srodata)/ {{print "LINK|" n "|" mm "|" $1 "|" $2}}\'; '
                         f'else echo "LINKFAIL|{name}|{m}|$(head -c 300 {d}/out.txt | tr \'\\n\' \' \')"; fi')
    out = run_in_container(units, "\n".join(lines) + "\n")
    got: dict[tuple[str, str], dict[str, int]] = {}
    res = {n: {"text": 0, "rodata": 0, "error": ""} for n in units}
    meta = {"profile": profile, "flags": f"{COMMON} {flags}", "link": "-Wl,--gc-sections, embedded runtime"}
    for line in out.splitlines():
        parts = line.split("|")
        if parts[0] == "LINK":
            _, n, m, sec, val = parts
            key = "text" if sec.startswith(".text") else "rodata"
            got.setdefault((n, m), {"text": 0, "rodata": 0})[key] += int(val)
        elif parts[0] == "LINKFAIL":
            res[parts[1]]["error"] = f"{parts[2]}: {parts[3]}"
        elif parts[0] in ("RTS", "COMPILER"):
            meta[parts[0].lower()] = parts[1]
    for n in units:
        a, b = got.get((n, "main")), got.get((n, "baseline_main"))
        if a and b and not res[n]["error"]:
            res[n]["text"], res[n]["rodata"] = a["text"] - b["text"], a["rodata"] - b["rodata"]
        elif not res[n]["error"]:
            res[n]["error"] = "no size output"
        res[n]["sum"] = res[n]["text"] + res[n]["rodata"]
    return {"meta": meta, "units": res}


def proof(d: Path) -> dict:
    """Totals from the newest gnatprove.out under the directory (after `admt prove`)."""
    outs = sorted(d.rglob("gnatprove.out"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not outs:
        return {"error": "no gnatprove.out under the directory; run admt prove first"}
    text = outs[0].read_text()
    m = re.search(r"Total\s+(\d+)\s+(\d+ \(\d+%\)|\.)\s+(\d+ \(\d+%\)|\.)\s+(\d+|\.)\s+(\d+|\.)", text)
    unproved = len(re.findall(r"not proved|unproved|might fail|medium:|high:", text))
    return {"file": str(outs[0]), "totals": m.groups() if m else None, "unproved_lines": unproved}


def table(title: str, res: dict, keys: tuple[str, ...]) -> str:
    rows = [f"{title} ({res['meta'].get('profile')}; compiler: {res['meta'].get('compiler', '?')}; rts: {res['meta'].get('rts', '?')})",
            "unit".ljust(28) + "".join(k.rjust(14) for k in keys)]
    for n, r in res["units"].items():
        rows.append(n.ljust(28) + ("".join(str(r.get(k, "")).rjust(14) for k in keys) if not r["error"] else f"  ERROR {r['error'][:90]}"))
    return "\n".join(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["sizes", "image", "compare", "proof"])
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--profile", choices=sorted(PROFILES), default="production")
    ap.add_argument("--json", help="write the full result here")
    a = ap.parse_args()
    result: dict = {}
    if a.command == "sizes":
        result = {"sizes": sizes(a.dirs, a.profile)}
        print(table("object text/rodata bytes", result["sizes"], ("text", "rodata", "instructions")))
    elif a.command == "image":
        result = {"image": image(a.dirs, a.profile)}
        print(table("bytes added to the linked image", result["image"], ("text", "rodata", "sum")))
    elif a.command == "compare":
        result = {"sizes": sizes(a.dirs, a.profile)}
        print(table("object text/rodata bytes", result["sizes"], ("text", "rodata", "instructions")))
        if all({"main.adb", "baseline_main.adb"} <= set(unit_files(d)) for d in a.dirs):
            result["image"] = image(a.dirs, a.profile)
            print(table("bytes added to the linked image", result["image"], ("text", "rodata", "sum")))
        else:
            print("image deltas skipped: add main.adb and baseline_main.adb to each directory")
        result["proof"] = {d.name: proof(d) for d in a.dirs}
        for n, p in result["proof"].items():
            print(f"proof {n}: {p.get('totals') or p.get('error')}, unproved lines {p.get('unproved_lines', '-')}")
        if len(a.dirs) == 2 and "image" in result:
            u = result["image"]["units"]
            n1, n2 = [d.name for d in a.dirs]
            if not u[n1]["error"] and not u[n2]["error"]:
                print(f"image delta {n2} minus {n1}: {u[n2]['sum'] - u[n1]['sum']} bytes (text {u[n2]['text'] - u[n1]['text']}, rodata {u[n2]['rodata'] - u[n1]['rodata']})")
    elif a.command == "proof":
        result = {"proof": {d.name: proof(d) for d in a.dirs}}
        for n, p in result["proof"].items():
            print(f"proof {n}: {p.get('totals') or p.get('error')}, unproved lines {p.get('unproved_lines', '-')}")
    if a.json:
        Path(a.json).write_text(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
