"""Prepare the two sealed event files and candidate-independent testbenches."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from .reference import INPUTS, OUTPUTS, replay, stimulus

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parent)


def encode(x):
    return json.dumps(x, separators=(",", ":"), sort_keys=True)


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def first(expected, observed):
    if len(expected) != len(observed):
        raise ValueError("wrong trace length")
    for i, (a, b) in enumerate(zip(expected, observed), 1):
        if b.keys() != OUTPUTS.keys():
            raise ValueError(f"wrong ports at {i}")
        for k, width in OUTPUTS.items():
            if type(b[k]) is not int or not 0 <= b[k] < (1 << width):
                raise ValueError(f"invalid {k} at {i}")
            if a[k] != b[k]:
                return dict(event=i, port=k, expected=a[k], observed=b[k])
    return None


def bench():
    lines = ["module tb;"]
    for kind, pins in (("reg", INPUTS), ("wire", OUTPUTS)):
        for name, width in pins.items():
            lines.append(f"{kind} [{width-1}:0] {name};")
    lines.append("Capture dut(" + ", ".join(f".{x}({x})" for x in (*INPUTS, *OUTPUTS)) + ");")
    lines.extend(["integer f, n, i;", "reg [12:0] data;", "initial begin",
                  "  sample_clk=0; log_clk=1; rst_n=1; #2;",
                  '  f=$fopen("pins.txt","r"); i=0;',
                  '  if (!f) begin $display("OPEN ERROR"); $finish; end',
                  '  n=$fscanf(f,"%b",data);', "  while (n==1) begin",
                  "    {offer,amplitude,take}=data[9:0];",
                  "    #2 rst_n=data[10]; #0 {sample_clk,log_clk}=data[12:11];",
                  "    #2 i=i+1;",
                  '    $display("%0d %b",i,{' + ",".join(OUTPUTS) + '});',
                  '    n=$fscanf(f,"%b",data);', "  end", "  $fclose(f);", "end", "endmodule"])
    return "\n".join(lines)+"\n"


def pack(row, widths):
    return "".join(format(row[k], f"0{width}b") for k, width in widths.items())


def generate(work):
    pins = stimulus()
    (work/"pins.txt").write_text("".join(pack(row, INPUTS)+"\n" for row in pins))
    (work/"tb.v").write_text(bench())
    report = dict(events=len(pins), questions={n: digest(HERE/n) for n in ("TASK.md","MODIFY.md")})
    for mode in ("initial", "modified"):
        edited = mode == "modified"
        states, model = replay(pins, edited)
        cases = ["threshold", "repeat"] + (["rearm", "all"] if edited else [])
        faults = {k: first(states, replay(pins, edited, k)[0]) for k in cases}
        for fault, pin in (("id_bit", "head_id"), ("sample_bit", "level"), ("stale", "pending")):
            bad = [row.copy() for row in states]
            i = next(i for i, row in enumerate(bad) if row["pending"] and
                     (fault != "stale" or not pins[i+1]["rst_n"]))
            bad[i+int(fault == "stale")][pin] ^= 1
            faults[fault] = first(states, bad)
        if not all(faults.values()):
            raise ValueError("missing fault")
        report[mode] = dict(accepted=len(model.accepted), delivered=len(model.delivered),
                            canceled=len(model.canceled), cover=model.cover, final=states[-1],
                            faults=faults, delivered_sha256=sha256(encode(model.delivered).encode()).hexdigest())
        (work/f"{mode}.jsonl").write_text("".join(encode(dict(inputs=p, expect=s))+"\n"
                                                for p,s in zip(pins,states,strict=True)))
        (work/f"{mode}.txt").write_text("".join(f"{i} {pack(state, OUTPUTS)}\n"
                                                for i,state in enumerate(states,1)))
    report["files"] = {p.name: digest(p) for p in work.iterdir()}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    if any(args.out.iterdir()):
        raise ValueError("use an empty directory")
    report = generate(args.out)
    if report != json.loads((HERE/"seal.json").read_text()):
        raise ValueError("changed questions, input calendar, oracle, controls or testbench")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
