"""Check a submitted snapshot without exposing either hidden sequence to the participant."""
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic_ns
import tomllib

from . import hardware
from .fix import RELAY


def split_regions(name, source):
    marker = "#" if name.endswith(".toml") else "//"
    tag = re.compile(rf"^[ \t]*{marker} (BEGIN|END) ([a-z_]+)[ \t]*\n", re.MULTILINE)
    fixed, regions = [], {}
    active = None
    start = 0
    for line in tag.finditer(source):
        op, label = line.groups()
        if op == "BEGIN":
            if active or label in regions:
                raise hardware.Rejected(f"{name}: nested or duplicate {label}")
            fixed.append(source[start:line.end()])
            start = line.end()
            active = label
        else:
            if active != label:
                raise hardware.Rejected(f"{name}: wrong end of {label}")
            regions[label] = source[start:line.start()]
            start = line.start()
            active = None
    if not regions or active:
        raise hardware.Rejected(f"{name}: missing edit boundary")
    fixed.append(source[start:])
    return fixed, regions


def changes(task, files):
    if files.keys() != task.start.keys():
        raise hardware.Rejected("expected exactly " + ", ".join(task.start))
    changed = []
    hunks = 0
    for name, old in task.start.items():
        fixed, regions = split_regions(name, old)
        actual, new = split_regions(name, files[name])
        if fixed != actual or new.keys() != regions.keys():
            raise hardware.Rejected(f"{name}: edited outside BEGIN/END")
        for label, before in regions.items():
            after = new[label]
            if before != after:
                changed.append(f"{name}:{label}")
                diff = SequenceMatcher(None, before.splitlines(True), after.splitlines(True), autojunk=False)
                hunks += sum(tag != "equal" for tag, *_ in diff.get_opcodes())
    return changed, hunks


def write_files(folder, files):
    # Only names from the fixed task contract are passed here.
    for name, source in files.items():
        with (folder / name).open("x", encoding="utf-8") as f:
            f.write(source)


def relay(log, box, folder):
    extra = {"chain.json": json.dumps(RELAY, indent=2) + "\n"}
    write_files(folder, extra)
    args = ["--library-root", "/stdlib"]
    code = hardware.run(log, "emit", [*box, "wiring", "emit", "chain.json", "chain", *args]).stdout
    extra["relay.xum"] = code.decode()
    (folder / "relay.xum").write_bytes(code)
    hardware.run(log, "check", [*box, "wiring", "check", "chain.json", "relay.xum", *args])
    return extra


# Independently spell out the expected schedule. The submitted script must run;
# a correct circuit alone is not evidence that the feedback actually drove it.
ORDERS = """version = 2
seed = 183
trace = true
[clock.clk]
period = 2
high = 1
first = 1
[driver.cancel_all]
rst = 1
offer = 0
token = 0
grant = 0
[driver.reply]
grant = "prev.busy"
[[phase]]
ticks = 2
use = ["cancel_all"]
[[phase]]
ticks = 2
drive = {rst=0, offer=1, token=91, grant=0}
[[phase]]
ticks = 2
drive = {rst=0, offer=0, token=9, grant=0}
[[phase]]
ticks = 2
drive = {rst=0, offer=0, token=3}
use = ["reply"]
on = "rising(clk)"
expect = {"before.code"=91, "after.busy"=0}
[[phase]]
ticks = 2
drive = {rst=0, offer=1, token=14, grant=0}
[[phase]]
ticks = 2
use = ["cancel_all"]
[[score]]
name = "orders"
accept = {"in.offer"=1, "before.ready"=1}
accept_on = "rising(clk)"
expected = ["in.token"]
deliver = {"before.busy"=1, "in.grant"=1}
deliver_on = "rising(clk)"
actual = ["before.code"]
order = "fifo"
timeout = 4
cancel = {"in.rst"=1}
[[cross]]
name = "response"
on = "rising(clk)"
axes = ["before.busy", "in.grant"]
bins = [[0,0], [1,0], [1,1]]
when = {"in.rst"=0}
"""


def feedback(report, box, folder, files, engine):
    write_files(folder, {"orders.toml": ORDERS})
    args = [*box, "bench", "top.xum", "--lib", "response.xum", "--engine", engine]
    test = hardware.run(report["tools"], "test", [*args, "--test", "feedback.xumb"])
    plan = hardware.run(report["tools"], "plan", [*args, "--plan", "orders.toml"])
    if test.stdout != plan.stdout:
        raise hardware.Rejected("feedback.xumb: incorrect tick-by-tick feedback")
    observed = json.loads(test.stdout)
    report["orders"] = observed["scores"]["orders"]
    if observed["engine"] != engine or observed["steps"] != 12:
        raise RuntimeError("unexpected feedback engine or tick count")
    deadline = observed["trace"][7]
    if (deadline["inputs"]["grant"] != 1 or deadline["before"]["code"] != 91
            or deadline["after"]["busy"] != 0):
        raise hardware.Rejected("feedback.xumb: expected delivery of 91 at tick 7")
    report["response"] = observed["crosses"]["response"]
    counts = [(row["first"], row["hits"]) for row in report["response"]]
    if counts != [(4, 2), (6, 1), (8, 1)]:
        raise hardware.Rejected("feedback.xumb: expected idle, blocked and served transactions")
    expected = dict(accepted=2, delivered=1, cancelled=1, pending=0)
    if observed["status"] != "sampled" or any(report["orders"][k] != v for k, v in expected.items()):
        raise hardware.Rejected("feedback.xumb: expected two accepted, one delivered and one cancelled")
    _, content = split_regions("feedback.xumb", files["feedback.xumb"])
    drive = re.sub("//[^\n]*", "", content["respond"]).strip()
    if not re.fullmatch(r"drive\s+grant\s*=\s*prev\s*\.\s*busy", drive):
        raise hardware.Rejected("feedback.xumb: grant must follow prev.busy directly")


def selected(report, box, task, files):
    try:
        value = tomllib.loads(files["xumi.toml"])
    except (tomllib.TOMLDecodeError, RecursionError) as err:
        raise hardware.Rejected(f"xumi.toml: {err}") from err
    if value not in [tomllib.loads(source["xumi.toml"]) for source in (task.start, task.solution)]:
        raise hardware.Rejected("xumi.toml: use only the provided package paths")
    record = hardware.run(report["tools"], "target", [*box, "project", "xumi.toml", "--inputs"])
    report["target"] = json.loads(record.stdout)["lock"]["target"]["selected"]
    if report["target"] != dict(device="safe", primitive="seal", toolchain="logic"):
        raise hardware.Rejected("xumi.toml: expected safe, seal, logic")


def extra_checks(report, exe, task, files, extra, engine):
    if not (task.feedback or task.target or task.typed):
        return
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        write_files(folder, files | task.target)
        box = hardware.native(exe, folder, typed=task.typed)
        if task.typed:
            extra.update(relay(report["tools"], box, folder))
        if task.feedback:
            feedback(report, box, folder, files, engine)
        if task.target:
            selected(report, box, task, files)


def group(checks):
    return dict(ok=all(item["ok"] for item in checks),
                compiled=all(item["compiled"] for item in checks),
                error="; ".join(item["error"] for item in checks if item["error"]),
                tools=[tool for item in checks for tool in item["tools"]], cases=[
                    {key: value for key, value in item.items() if key != "tools"} for item in checks])


def assess(exe, task, files, queued, *, orc=False):
    """Reuse only the submitted hardware, never predictions or simulator state."""
    begin = monotonic_ns()
    result = dict(scope=False, changed=[], hunks=0, queue_ns=begin - queued)
    other = dict(tools=[], ok=False, error="")
    extra = {}
    try:
        result["changed"], result["hunks"] = changes(task, files)
        result["scope"] = True
        extra_checks(other, exe, task, files, extra, "orc" if orc else "interpreter")
        other["ok"] = True
    except hardware.Rejected as error:
        other["error"] = str(error)[:1000]

    if result["scope"] and (not task.typed or "relay.xum" in extra):
        draft = hardware.Draft(exe, task, files | extra)
        public = group([draft.evaluate(0, full=True, orc=orc)])
        boundary = monotonic_ns()
        independent = group([draft.evaluate(i, full=True, orc=orc) for i in (1, 2)])
        # Additional checks cover only public requirements. They are never
        # replaced by the hidden replay, even when both hidden sequences pass.
        public["tools"] = other.pop("tools") + public["tools"]
        public["additional"] = other
        public["ok"] &= other["ok"]
        public["error"] = "; ".join(filter(None, [public["error"], other["error"]]))
    else:
        boundary = monotonic_ns()
        public = dict(other, compiled=False, cases=[])
        independent = dict(compiled=False, ok=False, cases=[], tools=[], error="no design")
    result.update(public=public, independent=independent, public_ns=boundary - begin,
                  oracle_ns=monotonic_ns() - boundary)
    return result
