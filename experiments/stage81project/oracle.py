"""Independent frame reference and external digital checks of the delivered RTL."""

from collections import Counter
from hashlib import sha256
import json
from random import Random
import subprocess

from . import MODEL, digest, require

PORTS = ("rst", "valid", "ready", "last", "data", "parity")


def frames(project, mode):
    rows = [json.loads(line) for line in (project/f"vectors/{mode}.jsonl").read_text().splitlines()]
    words = [row["inputs"] for row in rows]
    # Identical extended input sequence for both policies. Vary frame lengths,
    # drop incomplete frames and hold stalled beats until ready or reset.
    rng = Random(8101)
    for _ in range(400):
        previous = words[-1]
        if previous["valid"] and not previous["ready"] and not previous["rst"]:
            beat = dict(previous)
        else:
            beat = dict(valid=rng.randrange(2), data=rng.randrange(16), parity=rng.randrange(2),
                        last=int(rng.randrange(3) == 0))
        words.append(dict(beat, rst=int(rng.randrange(17) == 0), ready=rng.randrange(2)))
    events = Counter()
    buffered = []
    held = 0
    after = None
    evidence = []
    for number, beat in enumerate(words):
        strobe = 0
        if beat["rst"]:
            events["discard"] += bool(buffered)
            events["reset_with_offer"] += bool(beat["ready"] and beat["valid"])
            held = 0
            buffered.clear()
        elif beat["valid"] and beat["ready"]:
            buffered.append(beat["data"])
            if beat["last"]:
                events["consecutive"] += bool(after and after["done"])
                events["frames"] += 1
                strobe = 1
                ones = sum(word.bit_count() for word in buffered) + beat["parity"]
                held = int(ones % 2 != int(mode == "odd"))
                buffered.clear()
        else:
            events["stalled"] += bool(beat["valid"])
            events["invalid_last"] += bool(not beat["valid"] and beat["last"])
            events["hold_error"] += held
        before, after = after, dict(done=strobe, bad=held)
        if number < len(rows):
            require(after == rows[number]["expect"], f"{mode}: public example {number+1}")
        evidence.append(dict(inputs=beat, before=before, expect=after))
    require(len(rows) == 12 and len(events) == 7 and min(events.values()) > 0, "coverage")
    return evidence, dict(events)


def testbench(evidence):
    text = """module tb;
reg clk, rst, valid, ready, last, parity;
reg [3:0] data;
wire done, bad;
FrameCheck dut(.clk(clk),.rst(rst),.valid(valid),.ready(ready),.last(last),
               .data(data),.parity(parity),.done(done),.bad(bad));
initial begin
    clk=0;
"""
    for row in evidence:
        text += "    " + " ".join(f"{pin}={row['inputs'][pin]};" for pin in PORTS)
        text += ' #1; $display("%b%b", done,bad); clk=1; #1; $display("%b%b", done,bad); clk=0; #1;\n'
    return text+"end\nendmodule\n"


def hardware(project, work, evidence, *, faulty):
    work.mkdir()
    (work/"tb.v").write_text(testbench(evidence))
    expected = [None if bits is None else f"{bits['done']}{bits['bad']}"
                for row in evidence for bits in [row["before"], row["expect"]]]
    result = {}
    for family in ("logical", "bound"):
        for dialect in ("v", "sv"):
            name = family+"."+dialect
            source = project/"build"/name
            files = [source] + ([project/MODEL] if family == "bound" else [])
            version = "-g2012" if dialect == "sv" else "-g2005"
            subprocess.run(["iverilog", version, "-s", "tb", "-o", "design", *files, "tb.v"],
                           cwd=work, check=True, timeout=20)
            raw = subprocess.check_output(["vvp", "design"], cwd=work, timeout=20)
            actual = raw.decode().splitlines()
            require(len(actual) == len(expected), "partial hardware trace")
            wrong = [idx for idx, (x, y) in enumerate(zip(expected, actual)) if x is not None and x != y]
            require(bool(wrong) == (faulty and family == "bound"), (name, wrong[:5]))
            first = None
            if wrong:
                i = wrong[0]
                first = dict(sample=i//2+1, phase="after" if i%2 else "before",
                             expected=expected[i], actual=actual[i])
            result[name] = dict(rtl=digest(source), trace=sha256(raw).hexdigest(), wrong=len(wrong),
                                first=first)
    return result
