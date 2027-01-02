"""Only supported public attributes; no unobserved mode defaults."""
import json
from pathlib import Path
from frames import check
from probes import skip

ATTRS = {"base":(), "latch":("DFFMODE:FF", "DFFMODE:LATCH"), "global":("GSR:ENABLE","GSR:DISABLE"),
         "off":("CLKMUX:CLK","CLKMUX:0"), "high":("CLKMUX:CLK","CLKMUX:1"),
         "omit":("DFFMODE:FF",""), "restore":()}


def plans(tag, text):
    if tag.startswith("z"):
        for key, fields in ATTRS.items():
            updated = text
            if fields:
                a, b = fields
                old = "\t\t\t"+a+"\n"
                check(text.count(old) == 1, "ambiguous setting")
                updated = text.replace(old, "\t\t\t"+b+"\n" if b else "")
            yield key, updated
    else:
        src = "local6" if tag == "local" else "s2end3"
        yield "base", text
        yield "open", skip(text, [f"x2y0.{src},x2y0.sr0"])
        yield "restore", text


def main():
    root = Path("/out/storage")
    root.mkdir()
    jobs = 0
    for tag in ("z2", "z3", "early", "late", "local"):
        source = Path("/"+tag+".pnl").read_text()
        text = source[source.index("Pnl Version:"):]
        for edit, content in plans(tag, text):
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
