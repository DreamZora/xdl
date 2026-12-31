"""Validate the synchronous ingress and its domain-specific asynchronous integration."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage7a.runner import check_hierarchy, invoke, success
from experiments.stage8c import bench
from experiments.stage8c.hardware import FILES, replay
from experiments.stage8c.simulation import trace
from experiments.stage13.cases import Case
from experiments.stage13.hardware import logic
from experiments.stage46a.hardware import hardware

from .traffic import DATA, LOG, RESULT, calendar

HERE = Path(__file__).resolve().parent
FAULTS = {
    "early_admit": ("event_log.xum", "valid_a = awake & valid_a", "valid_a = valid_a",
                    (10, "ready_a", 1, 0)),
    "swap_source": ("event_log.xum", "cat(arb.source_b, arb.data_out)", "cat(!arb.source_b, arb.data_out)",
                    (13, "encoded", 67, 8259)),
    "pop_on_stall": ("event_log.xum", "accept link(consume)", "accept link(1)", (43, "head", 67, 134)),
    "lose_lock": ("lib/log/merge.xum", "(ready_out ? !choose_b : choose_b)", "!choose_b",
                  (92, "ready_a", 0, 1)),
    "skip_transfer": ("event_log.xum", "send link(pair.valid_out, pair.data_out)",
                      "send link(pair.valid_out & valid_a, pair.data_out)", (773, "room", 0, 1)),
}


def graph(top, family):
    children = dict(arb=f"{family}$flow$$merge$W$8", pair=f"{family}$flow$$join$A$9$B$5")
    return {top: children, **{k: {} for k in children.values()}}


def synchronous(work, compiler, root, family, rows):
    path = work / "ingress.xum"
    path.write_text(edit((HERE / path.name).read_text(), "import trial.flow", f"import {family}.flow"))
    cmd = [compiler, path.name, "--library-root", root]
    case = Case("ingress", {}, dict(clk=1, rst=1, **DATA, room=1), RESULT, rows)
    mapping = success(invoke(work, cmd, "--emit", "netmap"))
    calls = graph(case.name, family)
    check_hierarchy(json.loads(mapping)["definitions"], calls)
    (work / "map.json").write_text(mapping)
    (work / "vectors.jsonl").write_text(vectors_text(case))
    verify_trace(case, success(invoke(work, cmd, "--sim", "vectors.jsonl")))
    return hardware(work, cmd, case, calls, None)


def reset_policy(work, compiler, root, family):
    source = work / "event_log.xum"
    original = source.read_text()
    failures = {}

    # Both reset policies use complete modules. Verify the application retains
    # the state, data and handshake equations of the library version.
    def body(base, module):
        return (base / f"{module}.xum").read_text().split("        reg ", 1)[1]

    for module, site, line in (("join", "pair", 22), ("merge", "arb", 19)):
        require(body(root / family, module) == body(work / "lib/log", module),
                f"{module}: data equations diverged")
        mixed = edit(original, f"flow.{module}", f"previous.{module}")
        source.write_text(f"import {family}.flow as previous\n" + mixed)
        for fmt in FILES:
            bad = invoke(work, [compiler, source.name, "--library-root", "lib", "--library-root", root],
                         "--emit", fmt)
            prefix = f"event_log.xum:{line}:33: E_RESET: {site}.rst requires reset sync high(rst)"
            require(bad.returncode == 1 and not bad.stdout and bad.stderr.startswith(prefix), bad.stderr)
            failures[module] = prefix
    source.write_text(original)
    return failures


def asynchronous(work, cmd, rows, fault=None):
    (work / "events.jsonl").write_text("".join(json.dumps(dict(inputs=p, expect=e))+"\n" for p, e in rows))
    trace(invoke(work, cmd, "--events", "events.jsonl"), LOG, rows, False, fault)
    if not fault:
        trace(invoke(work, cmd, "--events", "events.jsonl", "--known-bits"), LOG, rows, True, None)
        defs = json.loads(success(invoke(work, cmd, "--emit", "netmap")))["definitions"]
        check_hierarchy(defs, graph(LOG.top, "log"))
        for module, item in defs.items():
            parent = module == LOG.top
            require(set(item["domains"]) == ({"tx", "rx"} if parent else {"tx"}), module)
            for name, info in item["domains"].items():
                reset = info["reset"]
                require(reset["mode"] == ("async_sync" if parent else "async")
                        and reset["active_high"] and reset["release_stages"] == (2 if parent else 0)
                        and reset["signal"] == ("rst" if parent else "xumi$tx$reset")
                        and info["clock"] == (name+"_clk" if parent else "clk") and info["edge"] == "rising",
                        (name, info))
    bench.prepare(work, LOG, rows)
    costs = {}
    for fmt, file in FILES.items():
        success(invoke(work, cmd, "--emit", fmt, "-o", file))
        replay(work, LOG, rows, fmt, fault)
        if not fault:
            mapped = json.loads((work / "mapped.json").read_text())["modules"][LOG.top]
            costs[fmt] = logic(mapped)
    return costs


def run(compiler, root):
    events, rows, result = calendar()
    family = "std" if (root / "std/flow.xum").is_file() else "trial"
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(HERE / "lib", work / "lib")
        (work / "event_log.xum").write_text((HERE / "event_log.xum").read_text())
        result["sync"] = synchronous(work, compiler, root, family, rows)
        result["reset_rejected"] = reset_policy(work, compiler, root, family)
        cmd = [compiler, "event_log.xum", "--library-root", "lib"]
        result["first"] = {}
        for key, (file, old, new, fault) in FAULTS.items():
            target = work / file
            original = target.read_text()
            target.write_text(edit(original, old, new))
            asynchronous(work, cmd, events[:fault[0]], fault)
            result["first"][key] = fault
            target.write_text(original)
        result["async"] = asynchronous(work, cmd, events)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE.parent / "lib")
    args = parser.parse_args()
    print(json.dumps(run(args.compiler.resolve(strict=True), args.library_root.resolve(strict=True)), indent=2))
