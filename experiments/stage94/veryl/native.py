"""Replay shared pre/post vectors on Veryl's four-state native interpreter."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ..check import bench
from ..spec import IDS, ports


def native_bench(key, count):
    ins, outs = ports(key)
    clocks = [k for k in ins if k.startswith("clk")]
    controls = [k for k in ins if k not in clocks]

    # Decode the packed stim.hex exported by the common pin bench, LSB first.
    fields = {k: ins[k] for k in controls + clocks}
    fields["sample_before"] = 1
    for phase in ("pre", "post"):
        fields.update({f"{phase}_{k}": width for k, width in outs.items()})
    data = {}
    offset = 0
    for name, width in reversed(fields.items()):
        data[name] = f"rows[i][{offset} +: {width}]"
        offset += width

    tb = ["#[test(replay)]", "module replay {", "#[allow(unassign_variable)]",
          f"var rows: logic<{offset}> [{count}];"]
    for clock in clocks:
        tb.append(f"inst {clock}: $tb::clock_gen;")
    for name, width in (ins | outs).items():
        if name not in clocks:
            kind = {"rst": "reset_sync_high", "rst_n": "reset_async_low"}.get(name, f"logic<{width}>")
            tb.append(f"var {name}: {kind};")
    tb.append("inst dut: Trial (" + ", ".join((*ins, *outs)) + ");")
    if key == "cdc":
        tb.append("inst idle: $tb::clock_gen;")

    tb.extend(["initial {", '$readmemh("stim.hex", rows);'])
    if key == "cdc":
        tb.extend(["rst_n = 1;", "idle.next();"])
    tb.append(f"for i in 0..{count} {{")
    tb.extend(f"{k} = {data[k]};" for k in controls)
    if key == "cdc":
        # Settle asynchronous reset before sampling, without pulsing either DUT clock.
        tb.append("idle.next();")
    for phase in ("pre", "post"):
        if phase == "pre":
            tb.append(f'if {data["sample_before"]} {{')
        for k in outs:
            expected = data[f"{phase}_{k}"]
            tb.append(f'$assert(!$isunknown({k}) && {k} == {expected}, '
                      f'"{key} step=%d {phase}.{k} expected=%h actual=%h", i, {expected}, {k});')
        if phase == "pre":
            tb.append("}")
            if key == "cdc":
                tb.append(f'if {data["clk_src"]} {{ clk_src.next(); }} else {{ idle.next(); }}')
            elif clocks:
                tb.append("clk.next();")
    tb.extend(["}", f'$display("PASS {key} {count}");', "$finish();", "}"])

    if key == "cdc":
        # Concurrent waits group simultaneous edges. Idle advances only the testbench.
        tb.extend(["initial {", "idle.next();", f"for i in 0..{count} {{", "idle.next();",
                   f'if {data["clk_dst"]} {{ clk_dst.next(); }} else {{ idle.next(); }}', "}", "}"])
    return "\n".join(tb + ["}", ""])


def replay(out, key):
    tool = Path("target/stage94/veryl/bin/veryl").resolve()
    with TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        for name in ("Veryl.toml", key + ".veryl"):
            shutil.copyfile(out / "projects" / key / name, work / name)
        count = bench(work, key)
        (work / "replay.veryl").write_text(native_bench(key, count))
        result = subprocess.run(
            [tool, "test", "--backend", "interpret", "--4state", "--format", "json", "--seed", "94"],
            cwd=work, env={**os.environ, "RAYON_NUM_THREADS": "2"}, text=True, capture_output=True,
            timeout=90,
        )
        if result.returncode:
            raise RuntimeError(f"{key}: {result.stderr}{result.stdout}")
        report = json.loads(result.stdout)
        test, = report["tests"]
        if (report["backend"] != "interpret" or test["status"] != "pass"
                or test.get("output", "").strip() != f"PASS {key} {count}"):
            raise RuntimeError(f"{key}: {report}")
        return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="output directory from veryl/build.sh")
    parser.add_argument("keys", nargs="*", help="case IDs, e.g. fifo0 mac1; defaults to all")
    args = parser.parse_args()
    for key in args.keys or IDS:
        if key not in IDS:
            parser.error(f"unknown case: {key}")
        print(key, {"steps": replay(args.out, key)}, flush=True)


if __name__ == "__main__":
    main()
