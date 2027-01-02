"""Probe endpoint metadata separately from the routing arc describing it."""
from pathlib import Path
import json
from frames import check


def edits(tag, text):
    x, y = (1,56) if tag.startswith("training") else (38,4)
    q = ["q[0]", "q[1]"]
    mi = ["mi[0]", "mi[1]"]
    subsets = dict(base=[], clock=["clk"], q=q, mi=mi, all=q+mi+["clk"], restore=[])
    if tag.startswith("training"):
        subsets.update(q0=q[:1], q1=q[1:], mi0=mi[:1], mi1=mi[1:], ce=["ce"], sr=["sr"])
    for label, drop in subsets.items():
        candidate = text
        for k in drop:
            old = f"\t\t\telement, {k}, [{x},{y}] ;\n"
            check(candidate.count(old)==1, "unique endpoint")
            candidate = candidate.replace(old, "")
        yield label, candidate


def main():
    root = Path("/out/pins")
    root.mkdir()
    jobs = 0
    for tag in ("training-2","training-3","test-2","test-3"):
        source = Path("/"+tag+".pnl").read_text()
        text = source[source.index("Pnl Version:"):]
        for edit, content in edits(tag,text):
            job = tag+"_"+edit
            folder = root/job
            folder.mkdir()
            with (folder/(job+".pnl")).open("x") as f:
                f.write(content)
            with (folder/(job+".adc")).open("xb") as f:
                f.write(Path("/"+tag+".adc").read_bytes())
            jobs += 1
    print(json.dumps(dict(controls=jobs)))


if __name__ == "__main__":
    main()
