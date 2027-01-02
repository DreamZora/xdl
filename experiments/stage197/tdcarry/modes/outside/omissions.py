"""Explicit or omitted controls on the same placed probe."""
from pathlib import Path
import json
import re
from frames import check


def edits(tag, text):
    group = ("CEMUX","CLKMUX","DFFMODE","GSR","SRMODE","SRMUX")
    lane = ("REG0_REGSET","REG0_SD","REG1_REGSET","REG1_SD")
    subsets = dict(base=(), shared=group, registers=lane, both=group+lane, clock=("CLKMUX",),
                   source=("REG0_SD","REG1_SD"), reset=("SRMUX",), enable=("CEMUX",), restore=())
    if tag == "training-2":
        for k in (*lane,"SRMODE","GSR"):
            subsets[k] = (k,)
    for label, drop in subsets.items():
        candidate = text
        for k in drop:
            candidate, n = re.subn(r"^\t\t\t"+k+r":\w+\n", "", candidate, flags=re.M)
            check(n == 1, "unique attribute")
        yield label, candidate


def main():
    root = Path("/out/omissions")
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
