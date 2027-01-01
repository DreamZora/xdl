"""Run a single sealed submission against one independent set of sampled pins.

Only trusted native tools and the selected design cross the isolation boundary.
The downstream run sees the exported design, never Xumi, its sources or Git.
"""
from collections import Counter
from functools import cache
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns

from ..stage133bind.sandbox import libs
from .task import Task


ROOT = Path(__file__).resolve().parents[2]
BOX = ("bwrap", "--die-with-parent", "--unshare-all", "--clearenv",
       "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp")
READ = {"sv": "read_verilog -sv dut.sv", "v": "read_verilog dut.v",
        "rtlil": "read_rtlil dut.il", "gates": "read_rtlil dut.il"}


class Rejected(Exception):
    """A design error, not a timed-out or unavailable tool."""


@cache
def _frontend(exe, typed):
    prefix = [*BOX, *libs([exe]), "--ro-bind", exe, "/xumi"]
    if typed:
        prefix.extend(("--ro-bind", ROOT / "stdlib", "/stdlib"))
    return prefix


def native(exe: Path, folder: Path, *, typed=False):
    return [*_frontend(exe.resolve(strict=True), typed), "--bind", folder.resolve(strict=True),
            "/work", "--chdir", "/work", "/xumi"]


@cache
def _downstream():
    # Ubuntu's Icarus binary locates ivlpp and its plugins from /proc/self/exe.
    binaries = {f"/usr/bin/{tool}": Path(shutil.which(tool)).resolve(strict=True)
                for tool in ("iverilog", "vvp", "yosys")}
    binaries["/bin/sh"] = Path("/bin/sh")  # Icarus preprocessing pipeline
    ivl = binaries["/usr/bin/iverilog"].parents[1] / "lib/x86_64-linux-gnu/ivl"
    plugins = [ivl / "ivl", ivl / "ivlpp", ivl / "vvp.tgt", *ivl.glob("*.vpi")]
    prefix = [*BOX, *libs([*binaries.values(), *plugins])]
    for dest, source in binaries.items():
        prefix.extend(("--ro-bind", source.resolve(strict=True), dest))
    # Yosys synth -noabc without -lut reads +/techmap.v, not the Python
    # helpers, vendor libraries or ABC installation in the host distribution.
    techmap = binaries["/usr/bin/yosys"].parents[1] / "share/yosys/techmap.v"
    return [*prefix, "--ro-bind", ivl, "/usr/lib/x86_64-linux-gnu/ivl",
            "--symlink", "lib/x86_64-linux-gnu", "/usr/x86_64-linux-gnu",
            "--ro-bind", techmap, "/usr/share/yosys/techmap.v"]


def run(log, op, argv, *, allow_failure=False):
    then = monotonic_ns()
    try:
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=45)
    except subprocess.TimeoutExpired as err:
        raise RuntimeError(f"{op}: timeout") from err
    log.append(dict(op=op, wait_ns=monotonic_ns() - then,
                    raw=len(proc.stdout) + len(proc.stderr), exit=proc.returncode))
    if proc.returncode:
        reason = proc.stderr.decode(errors="replace").strip() or proc.stdout.decode(errors="replace").strip()
        if proc.returncode < 0 or reason.startswith("bwrap:") or proc.returncode in (126, 127):
            raise RuntimeError(f"{op}: infrastructure error: {reason[:500]}")
        if not allow_failure:
            raise Rejected(f"{op}: {reason[:1000]}")
    return proc


def _inventory(task, ir):
    if ir.get("top") != "top":
        raise Rejected("expected a hierarchical top.xum with module top")
    defs = ir["definitions"]
    root = defs["top"]
    for key, expected in (("inputs", {"clk": 1, **task.inputs}), ("outputs", task.outputs)):
        pins = root["signature"][key]
        if {k: v["width"] for k, v in pins.items()} != expected:
            raise Rejected(f"unexpected {key}, required {expected}")
        for pin, width in expected.items():
            ty = {"clk": "clock", "rst": "reset" if task.typed else "bit"}.get(
                pin, "bit" if width == 1 else f"uint[{width}]")
            if pins[pin]["type"] != ty:
                raise Rejected(f"{pin}: expected {ty}")
    domains = root["domains"]
    if len(domains) != 1:
        raise Rejected("expected one clock domain")
    name, domain = next(iter(domains.items()))
    rst = domain["reset"] or {}
    if not (domain["edge"] == "rising" and domain["clock"] == "clk" and
            rst.get("signal") == "rst" and rst["mode"] == "sync" and rst["active_high"]):
        raise Rejected("requires a rising clk and active-high synchronous rst")
    for pin in (*task.inputs, *task.outputs):
        if pin != "rst" and root["signals"][pin]["domain"] != name:
            raise Rejected(f"{pin}: expected clock domain {name}")

    @cache
    def bits(symbol):
        unit = defs[symbol]
        if unit.get("memories") or unit.get("latch") or unit.get("sync_level"):
            raise Rejected(f"{symbol}: no memories, latches or synchronizers allowed")
        local = sum(v["width"] for v in unit["signals"].values() if v["role"] == "register")
        # Cache the cost of a definition, but charge every call, including duplicates.
        return local + sum(bits(site["definition"]) for site in unit.get("instances", {}).values())

    return bits("top")


def _packed(values, widths):
    if values.keys() != widths.keys():
        raise ValueError("incomplete oracle pins")
    result = []
    for name, width in widths.items():
        v = values[name]
        if type(v) is not int or not 0 <= v < 1 << width:
            raise ValueError(f"invalid oracle value for {name}: {v} at width {width}")
        result.append(f"{v:0{width}b}")
    return "".join(result)


def _testbench(task, work):
    # The compiled testbench depends only on the pin contract. It does not
    # contain the samples, their number, or the result of any previous run.
    n, m = sum(task.inputs.values()), sum(task.outputs.values())
    pins = [".clk(clock_pin)"]
    for group, signal in [(task.inputs, "stimulus"), (task.outputs, "observed")]:
        high = sum(group.values())
        for name, width in group.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise ValueError(f"invalid test pin {name}")
            pins.append(f".\\{name} ({signal}[{high-1}:{high-width}])")
            high -= width
    (work / "tb.sv").write_text(f"""module tb;
    reg clock_pin;
    reg [{n - 1}:0] stimulus;
    wire [{m - 1}:0] observed;
    reg [{m - 1}:0] prior, post;
    reg [{n + 2*m - 1}:0] sample_word;
    integer i, fd;
    top dut({', '.join(pins)});
    initial begin
        fd = $fopen("samples.bin", "r");
        if (!fd) $finish;
        clock_pin = 0;
        i = 0;
        while ($fscanf(fd, "%b", sample_word) == 1) begin
            {{stimulus, prior, post}} = sample_word;
            #1;
            if (i != 0 && observed !== prior) begin
                $display("FAIL %0d before expected=%b got=%b", i+1, prior, observed);
                $finish;
            end
            clock_pin = 1;
            #1;
            if (observed !== post) begin
                $display("FAIL %0d after expected=%b got=%b", i+1, post, observed);
                $finish;
            end
            clock_pin = 0;
            #1;
            i = i + 1;
        end
        if ($feof(fd)) $display("PASS %0d", i);
        $fclose(fd);
        $finish;
    end
endmodule
""")


def _compile(task, target, source, log):
    """Retain only the two compiled simulations and the synthesis statistics."""
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = [*_downstream(), "--bind", work, "/work", "--chdir", "/work"]

        def invoke(tool, *args):
            run(log, f"{target}:{tool}", [*cmd, f"/usr/bin/{tool}", *args])

        direct = target in ("rtlil", "gates")
        raw = "raw.v" if direct else "dut." + target
        (work / ("dut.il" if direct else raw)).write_bytes(source)
        script = READ[target] + "; hierarchy -check -top top; proc; check -assert; "
        if direct:
            script += "write_verilog -noattr raw.v; "
        script += ("synth -flatten -noabc; scc -expect 0; check -assert; "
                   "write_verilog -noattr mapped.v; write_json net.json")
        invoke("yosys", "-q", "-p", script)
        mapped = json.loads((work / "net.json").read_bytes())["modules"]["top"]
        expected = {k: ("input", w) for k, w in {"clk": 1, **task.inputs}.items()}
        expected.update({k: ("output", w) for k, w in task.outputs.items()})
        actual = {k: (v["direction"], len(v["bits"])) for k, v in mapped["ports"].items()}
        if actual != expected:
            raise Rejected(f"mapped pins differ: {actual}")
        cells = Counter(cell["type"] for cell in mapped["cells"].values())
        cells.pop("$scopeinfo", None)
        if any(not key.startswith("$_") or "LATCH" in key for key in cells):
            raise Rejected(f"unexpected generic cells: {sorted(cells)}")
        ff = sum(v for k, v in cells.items() if "DFF" in k)
        stats = dict(flops=ff, combinational=sum(cells.values()) - ff, cells=dict(cells))
        if direct:
            # Count built-in cells in the original RTLIL, before Yosys can
            # silently lower a word-level operation in a claimed gate output.
            kinds = re.findall(r"^\s*cell (\$\S+)", source.decode(), re.MULTILINE)
            if any(kind.startswith("$_") != (target == "gates") for kind in kinds):
                raise Rejected(f"{target}: wrong direct netlist level")
            stats["direct_cell_declarations"] = dict(Counter(kinds))
        _testbench(task, work)
        sims = {}
        for key, design in (("rtl", raw), ("net", "mapped.v")):
            mode = "-g2012" if design.endswith(".sv") else "-g2005"
            invoke("iverilog", mode, "-s", "tb", "-o", key, design, "tb.sv")
            sims[key] = (work / key).read_bytes()
        return stats, sims


def _external(task, rows, target, stats, sims, log):
    """A fresh VVP process and read-only samples per replay, even after a failure."""
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = [*_downstream(), "--ro-bind", work, "/work", "--chdir", "/work", "/usr/bin/vvp"]
        with (work / "samples.bin").open("x") as f:
            for i, row in enumerate(rows):
                before = _packed(row["before"], task.outputs) if i else "x" * sum(task.outputs.values())
                print(_packed(row["inputs"], task.inputs) + before + _packed(row["expect"], task.outputs),
                      file=f)
        report = dict(stats, cells=stats["cells"].copy())
        for key, sim in sims.items():
            (work / key).write_bytes(sim)
            proc = run(log, f"{target}:{key}:vvp", [*cmd, key])
            trace = proc.stdout.decode().splitlines()
            verdicts = [line for line in trace if line.startswith(("PASS ", "FAIL "))]
            if len(verdicts) != 1:
                raise RuntimeError(f"{target}/{key}: missing unique verdict: {trace[:2]}")
            verdict, = verdicts
            if verdict != f"PASS {len(rows)}":
                fail = re.fullmatch(
                    r"FAIL ([1-9][0-9]*) (before|after) expected=([01]+) got=([01xz]+)", verdict)
                if not fail or int(fail[1]) > len(rows) or fail.group(1, 2) == ("1", "before"):
                    raise RuntimeError(f"{target}/{key}: invalid verdict: {verdict}")
                expected = rows[int(fail[1]) - 1]["before" if fail[2] == "before" else "expect"]
                if fail[3] != _packed(expected, task.outputs) or fail[3] == fail[4]:
                    raise RuntimeError(f"{target}/{key}: inconsistent failure: {verdict}")
            report[key] = verdict
        return report


def _replay(box, args, rows, work, engine, log):
    with (work / "input.jsonl").open("x") as f:
        for row in rows:
            print(json.dumps(row, separators=(",", ":")), file=f)
    proc = run(log, engine, [*box, *args, "--sim", "input.jsonl", "--engine", engine],
               allow_failure=True)
    lines = proc.stdout.splitlines()
    mismatch = ""
    if proc.returncode:
        mismatch = proc.stderr.decode(errors="replace").strip()
        hit = re.search(r"E_MISMATCH: sample (\d+) phase=(before|after) signal=", mismatch)
        if not hit:
            raise Rejected(mismatch)
        if len(lines) != int(hit[1]) - 1 or len(lines) >= len(rows):
            raise RuntimeError("incorrect prefix before native mismatch")
    else:
        end = dict(engine=engine, samples=len(rows), checked=len(rows), status="ok")
        if len(lines) != len(rows) + 1 or json.loads(lines.pop()) != end:
            raise RuntimeError("unexpected native sample count or engine")
    for index, line in enumerate(lines, 1):
        row = rows[index - 1]
        if json.loads(line) != dict(sample=index, before=row.get("before"), after=row["expect"]):
            raise RuntimeError(f"invalid observation at sample {index}")
    return mismatch


class Draft:
    """Compile one immutable submission. Cache no vectors, state or verdicts."""

    def __init__(self, exe: Path, task: Task, files: dict[str, str]):
        self.exe = exe.resolve(strict=True)
        self.task = task
        self.sources = {k: files[k] for k in sorted(files) if k.endswith(".xum")}
        if "top.xum" not in self.sources or any(
                not re.fullmatch(r"[a-z][a-z0-9_]*\.xum", k) for k in self.sources):
            raise ValueError("invalid source name")
        self.args = ["top.xum"]
        for name in self.sources:
            if name != "top.xum":
                self.args += ["--lib", name]
        if task.typed:
            self.args += ["--library-root", "/stdlib"]
        self.artifacts = {}

    def _structure(self, work, box, record):
        task, log = self.task, record["tools"]
        ir = json.loads(run(log, "ir", [*box, *self.args, "--emit", "ir"]).stdout)
        record["elaborated"] = True
        record["state_bits"] = _inventory(task, ir)
        record["budget"] = record["state_bits"] <= task.max_state
        if task.wiring:
            (work / "wiring.json").write_text(json.dumps(dict(top="top", checks=task.wiring)))
            wire = run(log, "wiring", [*box, "wiring", "check", "wiring.json", *self.args],
                       allow_failure=True)
            if wire.returncode:
                record["error"] = wire.stderr.decode(errors="replace").strip()[:1000]
                return
            checked = json.loads(wire.stdout)["checked"]
            if checked.keys() != task.wiring.keys() or any(
                    (checked[pin]["role"], checked[pin]["width"]) != (role, width)
                    for pin, (role, width, _) in task.wiring.items()):
                raise RuntimeError("missing required wiring check")
        record["wiring"] = True

    def evaluate(self, which: int, *, hardware=True, full=False, orc=False) -> dict:
        """One isolated replay. The first call pays for hardware compilation."""
        task = self.task
        rows = task.vectors(which)
        if not rows or rows[0]["inputs"]["rst"] != 1 or "before" in rows[0]:
            raise ValueError("first sample must reset and check only after the edge")
        record = dict(elaborated=False, compiled=False, ok=False, tools=[], error="", samples=len(rows),
                      state_bits=None, budget=False, wiring=False, native_behavior=False,
                      rtl_behavior=None, net_behavior=None, behavior=False, hardware={})
        log = record["tools"]
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name, source in self.sources.items():
                (work / name).write_text(source)
            box = native(self.exe, work, typed=task.typed)
            try:
                self._structure(work, box, record)
                if hardware:
                    for target in READ if full else ("sv",):
                        reused = target in self.artifacts
                        if not reused:
                            code = run(log, target, [*box, *self.args, "--emit", target]).stdout
                            self.artifacts[target] = _compile(task, target, code, log)
                        info = _external(task, rows, target, *self.artifacts[target], log)
                        record["hardware"][target] = dict(info, reused=reused)
                    for kind in ("rtl", "net"):
                        record[kind + "_behavior"] = all(
                            info[kind].startswith("PASS ") for info in record["hardware"].values())
                engine = "orc" if orc else "interpreter"
                mismatch = _replay(box, self.args, rows, work, engine, log)
            except Rejected as err:
                record["error"] = str(err)[:1000]
                return record

        record["compiled"] = True
        record["native_behavior"] = not mismatch
        record["behavior"] = record["native_behavior"] and (
            not hardware or record["rtl_behavior"] and record["net_behavior"])
        record["ok"] = record["behavior"] and record["wiring"] and record["budget"]
        faults = [mismatch, record["error"]]
        for target, info in record["hardware"].items():
            faults.extend(f"{target}/{kind}: {info[kind]}" for kind in ("rtl", "net")
                          if info[kind].startswith("FAIL "))
        if not record["budget"]:
            faults.append(f"state {record['state_bits']} > {task.max_state} bits")
        record["error"] = "; ".join(filter(None, faults))[:1000]
        return record


def evaluate(exe: Path, task: Task, files: dict[str, str], which: int, *,
             hardware: bool = True, full: bool = False, orc: bool = False) -> dict:
    """One-shot entry point for a single vector set, without shared artifacts."""
    return Draft(exe, task, files).evaluate(which, hardware=hardware, full=full, orc=orc)
