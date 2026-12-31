"""F19: separate the unknown-address observation from the checked readbacks."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
# reset, write enable, bit to store, expected ROM byte after rising edge
ROWS = [(1, 1, 1, None), (0, 1, 1, 0xAF), (0, 0, 0, 0xAF),
        (0, 1, 0, 0xA5), (1, 1, 1, 0xA5)]


def bench():
    body = ["module tb; reg c=0,r,en,p; wire [7:0] q;",
            "Hidden top(.c(c),.r(r),.en(en),.p(p),.q(q)); initial begin"]
    for r, en, p, _ in ROWS:
        body.append(f'c=0; r={r}; en={en}; p={p}; #2 c=1; #1 $display("%b",q); #1;')
    return "\n".join(body + ["end endmodule"])


def run(directory, compiler, writable):
    def command(*args, inputs=None):
        return subprocess.run(args, cwd=directory, check=True, text=True, timeout=30,
                              input=inputs, stdout=subprocess.PIPE).stdout

    source = (HERE / "Hidden.xum").read_text()
    if not writable:
        source = source.replace("write pointer(0, p, en)", "write pointer(0, 0, 0)")
    (directory / "Hidden.xum").write_text(source)
    (directory / "tb.v").write_text(bench())
    xumi = (compiler, "Hidden.xum", "--image", "CODE=" + str(HERE / "code.hex"))
    events = "".join(json.dumps({"inputs": dict(c=c, r=r, en=en, p=p)}) + "\n"
                     for r, en, p, _ in ROWS for c in (0, 1))
    lines = command(*xumi, "--events", "-", "--known-bits", inputs=events)
    *trace, summary = map(json.loads, lines.splitlines())
    if len(trace) != 2 * len(ROWS) or summary.get("status") != "ok":
        raise ValueError("incomplete interpreter trace")
    old = None
    for index, row in enumerate(trace):
        if index % 2 and writable:
            old = ROWS[index // 2][3]
        expected = {"known": 0 if old is None else 255, "value": old or 0}
        if row["event"] != index + 1 or row["after"]["q"] != expected:
            raise ValueError(f"event {index+1} expected {expected}, got {row}")
    print("writable" if writable else "disabled", "interpreter", "xxxxxxxx", "OK")

    for target in ("sv", "v", "rtlil", "gates"):
        rtl = target in ("sv", "v")
        (directory / "raw").write_text(command(*xumi, "--emit", target))
        read = "read_verilog -sv raw" if rtl else "read_rtlil raw"
        if not rtl:
            command("yosys", "-qp", read + "; write_verilog -noattr direct")
        command("yosys", "-qp", read + "; synth -noabc -top Hidden; write_verilog -noattr post")
        first = []
        for path in (("raw" if rtl else "direct"), "post"):
            command("iverilog", "-g2012", "-s", "tb", "-o", "sim", path, "tb.v")
            words = command("vvp", "sim").splitlines()
            if len(words) != len(ROWS) or any(not re.fullmatch("[01x]{8}", w) for w in words):
                raise ValueError(f"{target} {path}: invalid trace {words}")
            first.append(words[0])
            for n, (word, (_, _, _, byte)) in enumerate(zip(words, ROWS), 1):
                if writable and byte is not None and word != f"{byte:08b}":
                    raise ValueError(f"{target} {path} edge {n}: expected {byte:08b}, got {word}")
        print(f"  {target:5} {first[0]} -> {first[1]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="target/release/xumi", type=Path)
    args = parser.parse_args()
    for active in (False, True):
        with tempfile.TemporaryDirectory() as temp:
            run(Path(temp), args.compiler.resolve(), active)
    print("Known-address readbacks passed. Unknown addresses are observations only.")
