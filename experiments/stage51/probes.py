"""Exercise advertised and deliberately absent capabilities on all three builds."""
import json
import subprocess

from ..stage18.__main__ import check_default, digest, require
from ..stage18.source import contents

# Sources for negative tests were not yet present in the old packages.
REFERENCE = "cbead8049f8d4dc3bf23c2179b53108ec057f6d437bef536028d76eb60e971a7"
BLOCK = "examples/native/BlockFold.xdl"
METER = "examples/stage61/EventMeter.xdl"
TOGGLE = "examples/stage61/Toggle.xdl"
BUDGET = "examples/stage63/budgets.xdlt"


def confirm(root, meta, binaries):
    def run(name, *args, error=None):
        result = subprocess.run([binaries[name], *args], cwd=root, capture_output=True,
                                env={} if name == "static" else None, timeout=20)
        if error:
            require(result.returncode == 1 and error.encode() in result.stderr,
                    (name, args, "expected", error, result.stderr))
        else:
            require(result.returncode == 0 and not result.stderr, (name, args, result.stderr))
        return result.stdout

    def compare(*args):
        outputs = [run(name, *args) for name in binaries]
        require(len(set(outputs)) == 1, ("different outputs", args))
        return outputs[0]

    native = "native" in meta["features"]
    reset = "reset-budgets" in meta["features"]
    require(compare("--version") == f"xdl {meta['version']}\n".encode(), "program version")
    check_default(root, native=native)
    flags = ("examples/blink/next.xdl", "-P", "CLK_HZ=6", "--sim", "examples/blink/short.jsonl",
             "--engine", "orc")
    run("default", *flags, error="E_TARGET")
    summary = json.loads(run("orc", *flags).splitlines()[-1])
    require(summary == dict(samples=5, checked=5, engine="orc", status="ok"), "ORC probe")

    results = {"self_check": "ok"}
    if native:
        checks = {}
        for fmt in ("signature", "ir", "netmap", "sv", "v", "rtlil", "gates"):
            checks[fmt] = digest(compare(BLOCK, "--emit", fmt))
        checks["trace"] = digest(compare(BLOCK, "--sim", "examples/native/short.jsonl"))
        results["native"] = checks
    else:
        (root / BLOCK).parent.mkdir(parents=True, exist_ok=True)
        (root / BLOCK).write_bytes(contents(REFERENCE, BLOCK))
        for name in binaries:
            run(name, BLOCK, "--emit", "signature", error="E_SYNTAX")
        results["native"] = "rejected E_SYNTAX"

    inputs = {}
    for path in (METER, TOGGLE, BUDGET):
        source = contents(meta["commit"] if reset else REFERENCE, path)
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(source)
        inputs[path] = digest(source)
    results["reset_inputs"] = inputs
    flags = (METER, "--lib", TOGGLE, "--timing", BUDGET, "--emit", "timing")
    if reset:
        timing = compare(*flags)
        budgets = [port for port in json.loads(timing)["io_budgets"] if port.get("reset")]
        require(len(budgets) == 2 and {port["port"] for port in budgets} == {"rx_rst", "tx_rst"},
                "reset coverage")
        for port in budgets:
            wanted = dict(clock=port["port"][:2]+"_clk", edge="rising", active_high=True,
                          min_ns="1/10", max_ns="1/5", register_bits=6, clocked_memories=0)
            require(all(port[key] == value for key, value in wanted.items()), port)
        results["reset"] = dict(timing=digest(timing),
                                bits={p["port"]: p["register_bits"] for p in budgets})
    else:
        for name in binaries:
            run(name, *flags, error="E_TIMING_UNSUPPORTED")
        results["reset"] = "rejected E_TIMING_UNSUPPORTED"
    return results
