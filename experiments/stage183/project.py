"""One selected project for simulation, publication, stale-input rejection and recovery."""
import json
import subprocess

from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage141events.__main__ import expected
from .oracle import INPUTS, OUTPUTS, encoded
from .system import LIBS, SANDBOX, design, invoke, json_result, replace, request, session


def project(config):
    return ["project", "xumi.toml", "--config", config, "--events"]


def plan(cmd, config):
    result = json_result(cmd, *project(config)[:-1], "--plan")
    inputs = result["design"]
    require(result["status"] == "not_run" and result["config"] == config
            and result["format"] == "xumi-project-plan-v1" and result["identity"], result)
    require(inputs["top"] == SANDBOX + "/sorter.xum" and inputs["module"] == "sorter"
            and inputs["params"] == ({"NET": True} if config == "net" else {})
            and inputs["tests"] == {"deliveries": f"{SANDBOX}/{config}.jsonl"}
            and inputs["timing"] == [SANDBOX+"/periods.xumt"]
            and set(inputs["libs"]) == {f"{SANDBOX}/{lib}" for lib in LIBS}
            and set(inputs["libraries"]) == {"std.stream", "local.handoff"}, inputs)
    return result


def short(cmd, config, identity, count):
    raw = invoke(cmd, *project(config), "--summary")
    summary = json.loads(raw)
    require(len(raw.encode()) <= 1024 and summary == dict(
        format="xumi-project-summary-v1", top="sorter", config=config, status="passed",
        identity=identity, engine="interpreter", events=count, checked=count, tests=1,
        after_values=count * len(OUTPUTS)), summary)
    return summary


def clocks(cmd, config):
    timing = json_result(cmd, *project(config), "--emit", "timing")
    pins = {clock["port"]: int(clock["period_ns"]) for clock in timing["clocks"]}
    require(pins == {"belt_clk": 20, "gate_clk": 50} and not timing["unconstrained_clocks"], pins)
    require(set(timing["unconstrained_io"]) == (INPUTS.keys() | OUTPUTS.keys()) - pins.keys()
            and timing["sta"] == "not_run", "unbudgeted I/O was marked checked")
    actual = {f'{b["instance"]}.{b["port"]}': b["root_port"] for b in timing["clock_bindings"]}
    expected = {f"{instance}.{name}": name for instance in ("sorter.decks", "sorter.decks.path")
                for name in pins}
    for child in ("choose", "staging"):
        expected[f"sorter.decks.path.{child}.clk"] = "belt_clk"
    expected.update({"sorter.decks.path.cross_gate.clk_src": "belt_clk",
                     "sorter.decks.path.cross_gate.clk_dst": "gate_clk",
                     "sorter.report.clk": "gate_clk", "sorter.report.batch.clk": "gate_clk",
                     "sorter.ledger.clk": "gate_clk"})
    require(len(actual) == len(timing["clock_bindings"]) and actual == expected, actual)
    return dict(period_ns=pins, bindings=actual, sta=timing["sta"], io="unbudgeted")


def bindings(case, cmd, config, summary, artifacts):
    args = project(config)
    mode = "net" if config == "gross" else "gross"
    mapping = json_result(cmd, *args, "--emit", "map")
    require(mapping == json_result(cmd, *design(config), "--emit", "map")
            and len(mapping["timing_files"]) == 1, "direct and project sources differ")
    paths = mapping["paths"]
    require(paths["sorter.decks.scale_a"] == paths["sorter.decks.scale_b"], paths)
    deck = mapping["definitions"][paths["sorter.decks"]]
    slots = deck["instances"]
    text = (case / "dispatch.xum").read_text().splitlines()
    sites = {}
    for name in ("scale_a", "scale_b"):
        site = slots[name]["source"]
        require(f"inst {name} = weigh" in text[site["line"]-1], site)
        sites[name] = site
    for fmt in ("sv", "v"):
        filename = f"{config}.{fmt}"
        output = json_result(cmd, *args, "--summary", "--emit", fmt, "--map", "-o", filename)
        pair = output.pop("artifacts")
        require(output == summary and pair == {fmt: filename, "map": filename+".map.json"}, output)
        rtl = case / filename
        saved = json.loads((case / pair["map"]).read_text())
        require(saved["target"] == fmt and saved["outputs"][fmt] == mapping["outputs"][fmt]
                and rtl.read_text() == artifacts[fmt], pair)
        verify = ["--verify-map", pair["map"], "--verify-"+fmt, filename]
        require(not invoke(cmd, *project(mode), *verify, code=1, error="E_STALE_MAP"), mode)
        with replace(rtl, rtl.read_text()+"// stale copy\n"):
            require(not invoke(cmd, *args, *verify, code=1, error="E_STALE_RTL"), mode)
        timing = case / "periods.xumt"
        with replace(timing, edit(timing.read_text(), "50ns", "51ns")):
            require(plan(cmd, config)["identity"] != summary["identity"], "stale period")
            require(not invoke(cmd, *args, *verify, code=1, error="E_STALE_MAP"), "stale map")
        checked = json_result(cmd, *args, *verify)
        require(checked["verified"] == ["map", fmt] and checked["identity"] == summary["identity"],
                checked)
        kit = f"{config}_{fmt}"
        export = ["export", *args[1:], "--format", fmt, "--out", kit]
        manifest = json_result(cmd, *export)
        require(json_result(cmd, *export, "--check") == manifest
                and manifest["project"]["identity"] == summary["identity"]
                and manifest["project"]["verification"] ==
                dict(checked=summary["checked"], events=True, tests=1)
                and (case / kit / ("design."+fmt)).read_text() == artifacts[fmt]
                and json.loads((case / kit / "map.json").read_text()) == mapping, kit)
    return dict(calls=sites, shared=paths["sorter.decks.scale_a"], fixed=["sv", "v"])


def late(case, cmd, config, rows, engine, summary):
    # Only the receiving site's final registered side effect is wrong.
    index = len(rows)-8
    before, actual = (r["expect"] for r in rows[index-2:index])
    require(before["count"] == 5 and before["posted"] and actual["count"] == 6, index)
    fault = rows[index-1] | {"expect": actual | {"count": 5}}
    source = case / (config+".jsonl")
    with replace(source, encoded([*rows[:index-1], fault]) + "invalid\n"):
        diagnostic = None
        for opts in ([], ["--summary"], ["--summary", "--emit", "sv", "--map", "-o", "late.sv"]):
            result = subprocess.run([*cmd, *project(config), *opts], text=True, capture_output=True,
                                    timeout=90)
            require(result.returncode == 1 and not result.stdout, (opts, result.stderr[:512]))
            error = json.loads(result.stderr)
            bad = error["diagnostic"]["event"]
            require(error["code"] == "E_MISMATCH" and bad == dict(
                kind="event", index=index, phase="after", signal="count", expected=5, actual=6,
                inputs=fault["inputs"]) and error["diagnostic"]["secondary"]["line"] == index, error)
            if diagnostic is not None:
                require(diagnostic == error, (diagnostic, error))
            diagnostic = error
        require(not list(case.glob("late.sv*")), "incomplete publication")
        job = request(config, engine) | {"capture": True}
        reply, = session(cmd, [job], code=1)
        require(not reply["ok"] and reply["diagnostic"]["event"] == bad
                and reply["trace"] == expected(rows, engine)[:index-1], reply.get("diagnostic"))
        bundle = f"late_{config}.json"
        (case / bundle).write_text(json.dumps(reply["bundle"]))
        result = json_result(cmd, "--replay-bundle", bundle, "--verify-files")
        require(result["reproduced"] and result["diagnostic"]["event"] == bad, result)
    omitted = rows[:-1] + [dict(inputs=rows[-1]["inputs"])]
    with replace(source, encoded(omitted)):
        require(not invoke(cmd, *project(config), "--summary", code=1, error="E_TRACE"),
                "accepted a missing observation")
    require(short(cmd, config, summary["identity"], len(rows)) == summary, "failed to recover")
    return bad


def check(case, cmd, rows, engine, designs):
    report, exchange, reference = {}, [], []
    for config, entries in rows.items():
        selection = plan(cmd, config)
        summary = short(cmd, config, selection["identity"], len(entries))
        legacy = json_result(cmd, *project(config))
        trace = legacy["units"]["@root"]["traces"]["deliveries"]
        require(legacy["status"] == "passed" and trace["events"] == trace["checked"]
                == summary["checked"] and trace["status"] == "ok", trace)
        report[config] = dict(summary=summary, compiler=legacy["compiler_sha256"],
                              trace=trace, clocks=clocks(cmd, config),
                              published=bindings(case, cmd, config, summary, designs[config]["sorter"]),
                              late=late(case, cmd, config, entries, engine, summary))
        for operation, result in (({"plan": True}, selection), ({"summary": True, "events": True}, summary)):
            exchange.append(dict(version=1, top="xumi.toml", project={"config": config} | operation))
            reference.append(result)
    require(report["net"]["summary"]["identity"] != report["gross"]["summary"]["identity"], report)
    replies = session(cmd, exchange + exchange[:2])
    for raw, want in zip(replies, reference + reference[:2], strict=True):
        require(raw["ok"] and raw["project"] == want, (raw.get("diagnostic"), want["config"]))
    return report
