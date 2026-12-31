"""Check maps and play all targets before and after synthesis in fresh tool processes."""
from collections import Counter
import json

from ..stage7a.runner import check_ports
from ..stage7d.measure import digest
from ..stage8b.hardware.audit import mapped
from ..stage8c.hardware import FILES
from ..syntax.check import packed
from ..syntax.verify_rtl import run
from . import INPUTS, OUTPUTS

TOP = "SampleHub"
MEMORIES = {"Capture": ("samples$slots", "sensor", 4, 21), "Latest": ("cells", "host", 8, 16)}
PATHS = {"SampleHub": "SampleHub", "SampleHub.bank": "Latest",
         "SampleHub.bank.incoming": "sample$codec$$Unpack",
         "SampleHub.bank.incoming.expand": "sample$codec$$ByteMask",
         "SampleHub.ingress": "Capture", "SampleHub.ingress.encoded": "sample$codec$$Pack"}


def emit(project, command, work):
    run(project, *command, "--emit", "netmap", "-o", work/"map.json")
    doc = json.loads((work/"map.json").read_text())
    if doc["paths"] != PATHS or doc["sources"] != {
        path.relative_to(project).as_posix(): digest(path) for path in project.rglob("*.xum")
    }:
        raise ValueError("unexpected hierarchy or input")
    for module, (store, domain, depth, width) in MEMORIES.items():
        info = doc["definitions"][module]["memories"][store]
        if (info["domain"], info["width"], info["depth"], info["read"]["mode"],
                info["image"]) != (domain, width, depth, "read_now", None):
            raise ValueError(f"unexpected storage for {module}")
    check = ["--verify-map", work/"map.json"]
    hashes = {}
    for target, file in FILES.items():
        run(project, *command, "--emit", target, "-o", work/file)
        hashes[target] = digest(work/file)
        if hashes[target] != doc["outputs"][target]["sha256"]:
            raise ValueError(f"{target} output changed")
        check.extend(["--verify-"+target, work/file])
    result = json.loads(run(project, *command, *check))
    if result != dict(ok=True, top=TOP, verified=["map", *sorted(FILES)]):
        raise ValueError(f"map verification failed: {result}")
    return dict(sources=doc["sources"], outputs=hashes, netmap=digest(work/"map.json"))


def bench():
    pins = ", ".join(f".{p}({p})" for p in INPUTS | OUTPUTS)

    def declare(kind, ports):
        return "\n".join(f"    {kind} [{w-1}:0] {p};" for p, w in ports.items())

    controls = ", ".join(list(INPUTS)[2:])
    return f"""module tb;
{declare("reg", INPUTS)}
{declare("wire", OUTPUTS)}
    {TOP} dut({pins});
    integer fd;
    reg [{sum(INPUTS.values())-1}:0] stimulus;
    reg next_sensor, next_host;
    initial begin
        sensor_clk = 0; host_clk = 0; rst_n = 1;
        fd = $fopen("pins.bin", "r");
        while ($fscanf(fd, "%b\\n", stimulus) == 1) begin
            #5 {{next_sensor, next_host, {controls}}} = stimulus;
            #0 {{sensor_clk, host_clk}} = {{next_sensor, next_host}};
            #1 $display("%b", {{{', '.join(OUTPUTS)}}});
        end
        $display("PASS");
    end
endmodule
"""


def prepare(work, rows):
    (work/"pins.bin").write_text("".join(packed(INPUTS, r["inputs"])+"\n" for r in rows))
    (work/"bench.v").write_text(bench())


def compare(rows, text, physical=None):
    lines = text.splitlines()
    if len(lines) != len(rows)+1 or lines[-1] != "PASS":
        raise ValueError("truncated RTL replay")
    first = None
    for i, row in enumerate(rows):
        value = lines[i]
        if physical is not None:
            # Only the deliberate unguarded RAM variant can have unknowns. Compare every bit.
            if list(OUTPUTS)[-1] != "reply_value":
                raise ValueError("expected reply_value in low bits")
            expected = packed(OUTPUTS, row["expect"])[:-16]+physical[i]
            if expected != value:
                raise ValueError(f"unguarded event {i} expected {expected} got {value}")
            continue
        if len(value) != sum(OUTPUTS.values()) or set(value)-set("01"):
            raise ValueError(f"event {i} unknown or malformed DUT output {value}")
        if first is None and value != packed(OUTPUTS, row["expect"]):
            offset = 0
            for pin, width in OUTPUTS.items():
                actual = int(value[offset:offset+width], 2)
                want = row["expect"][pin]
                if actual != want:
                    first = dict(event=i, pin=pin, expected=want, actual=actual)
                    break
                offset += width
    return first


def raw_structure(modules, target):
    if set(modules) != set(PATHS.values()):
        raise ValueError("source hierarchy changed")
    root = modules[TOP]
    check_ports(root, INPUTS, OUTPUTS)
    for which, domains in (("ingress", ("sensor", "host")), ("bank", ("host",))):
        pins = root["cells"][which]["connections"]
        for domain in domains:
            clock = domain+"_clk"
            reset = f"xumi${domain}$reset"
            chain = root["netnames"][f"xumi${domain}$release"]["bits"]
            if (len(set(chain)) != 2 or chain[1:] != pins[reset] or
                    pins[clock] != root["ports"][clock]["bits"] or
                    pins["rst_n"] != root["ports"]["rst_n"]["bits"]):
                raise ValueError(f"{which} {domain} wrong clock or reset connection")
    result = {}
    for module, (_, domain, depth, width) in MEMORIES.items():
        block = modules[module]
        cells = block["cells"].values()
        clock = block["ports"][domain+"_clk"]["bits"]
        if target == "gates":
            ff = [c for c in cells if c["type"] == "$_DFFE_PP_"]
            if len(ff) != depth*width or any(c["connections"]["C"] != clock for c in ff):
                raise ValueError(f"{module} wrong clock or missing storage bits")
            result[module] = dict(enabled_flops=len(ff))
        else:
            memory, = [c for c in cells if c["type"] == "$mem_v2"]
            params = memory["parameters"]
            shape = dict(WIDTH=width, SIZE=depth, RD_PORTS=1, WR_PORTS=1, RD_CLK_ENABLE=0,
                         WR_CLK_ENABLE=1, WR_CLK_POLARITY=1)
            if ({k: int(params[k], 2) for k in shape} != shape or params["INIT"] != "x"*(depth*width)
                    or memory["connections"]["WR_CLK"] != clock):
                raise ValueError(f"{module} unexpected memory shape, initial state or clock")
            result[module] = dict(depth=depth, width=width, read=1, write=1)
    return result


def synthesized(modules):
    if set(modules) != {TOP}:
        raise ValueError("unflattened design")
    top = modules[TOP]
    check_ports(top, INPUTS, OUTPUTS)
    cells = {k: c for k, c in top["cells"].items() if c["type"] != "$scopeinfo"}
    report = mapped(dict(cells=cells))
    clocks = {top["ports"][p]["bits"][0]: p for p in ("sensor_clk", "host_clk")}
    flops = Counter(clocks[c["connections"]["C"][0]] for c in cells.values() if "DFF" in c["type"])
    if set(flops) != set(clocks.values()) or sum(flops.values()) != report["flops"]:
        raise ValueError("unaccounted sequential cell or clock")
    return report | dict(by_clock=dict(flops))


def replay(work, target, rows, fault=None, physical=None):
    """Fresh conversion and synthesis, so the raw Verilog writer cannot affect optimization."""
    file = FILES[target]
    direct = target in ("rtlil", "gates")
    raw = "raw.v" if direct else file
    reader = {"sv": "read_verilog -sv", "v": "read_verilog"}.get(target, "read_rtlil")
    load = f"{reader} {file}; hierarchy -check -top {TOP}; "
    prepare(work, rows)
    # The IL frontends receive complete structural netlists. Only Verilog needs proc.
    convert = "write_verilog -noattr raw.v; " if direct else "proc; opt_clean; memory_share; memory_collect; "
    run(work, "yosys", "-q", "-p", load+convert+"check -assert; write_json raw.json")
    run(work, "yosys", "-q", "-p", load+f"synth -flatten -top {TOP} -noabc; check -assert; "
        "scc -expect 0; select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
    result = {}
    if fault is None and physical is None:
        result["storage"] = raw_structure(json.loads((work/"raw.json").read_bytes())["modules"], target)
        result["mapped_cells"] = synthesized(json.loads((work/"mapped.json").read_bytes())["modules"])
    for phase, file in (("raw", raw), ("mapped", "mapped.v")):
        lang = "-g2012" if file.endswith(".sv") else "-g2001"
        run(work, "iverilog", lang, "-tnull", file)
        run(work, "iverilog", lang, "-s", "tb", "-o", phase, file, "bench.v")
        diff = compare(rows, run(work, "vvp", phase, timeout=90), physical)
        if diff != fault:
            raise ValueError(f"{target}/{phase} expected {fault}, got {diff}")
        result[phase] = len(rows) if fault is None else diff
    return result
