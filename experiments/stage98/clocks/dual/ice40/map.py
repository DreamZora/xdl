"""Explicit HX1K experiment: map one checked dual-edge sample/hold to fixed board pins."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def check(ok, message, at=None):
    if not ok:
        location = f"{at['line']}:{at['column']}: " if at else ""
        raise ValueError(location + message)


def check_leaf(ir):
    check(ir["format"] == "xumi-ir-v1" and not ir["latch"] and len(ir["domains"]) == 1,
          "expected a single clock domain")
    domain, spec = next(iter(ir["domains"].items()))
    check(spec["edge"] == "both" and spec["clock"] == "clk"
          and spec["reset"] == dict(mode="sync", active_high=False, signal="rst_n",
                                    priority="before_update", release_stages=0),
          "expected both(clk), synchronous active-low rst_n", spec["at"])
    signals = ir["signals"]
    registers = [k for k, s in signals.items() if s["role"] == "register"]
    check(len(registers) == 1 and len(signals) == 6 and not ir["sync_level"]
          and not any(ir.get(k) for k in ("instances", "memories", "channels")),
          "expected exactly one register and five ports")
    state = registers[0]
    for pin, role in {"clk": "clock", "rst_n": "reset", "enable": "data",
                      "d": "data", "q": "data"}.items():
        port = signals.get(pin, {})
        check(port.get("port_role") == role and port["width"] == 1
              and port["role"] == ("output" if pin == "q" else "input"),
              f"board pin {pin} missing or incompatible")

    reg = signals[state]
    nodes = ir["nodes"]

    def ref(i):
        node = nodes[i]
        check(node["op"] == "ref" and node["width"] == 1,
              "expected a direct one-bit reference", node["at"])
        return node["signal"]

    reset = nodes[reg["reset_value"]]
    update = nodes[reg["next"]]
    check(reg["domain"] == domain and reg["width"] == 1 and reset["op"] == "const"
          and reset["value"] == 0, "expected a one-bit register with reset value 0", reset["at"])
    output = signals["q"]["drive"]
    check(ref(output) == state, "expected q driven directly by the register", nodes[output]["at"])
    check(update["op"] == "mux" and [ref(i) for i in update["args"]] == ["enable", "d", state],
          "expected enable ? d : held state", update["at"])
    return update["at"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("source", type=Path)
    args = cli.parse_args()
    raw = subprocess.check_output([args.compiler.resolve(), args.source.resolve(), "--emit", "ir"],
                                  timeout=30)
    loc = check_leaf(json.loads(raw))
    print(f"// xumi:{loc['line']}:{loc['column']} dual-edge sample, after reset only")
    print(Path(__file__).with_name("dual_sample.v").read_text(), end="")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"E_DUAL: {exc}")
