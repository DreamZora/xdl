"""Separate constant enable attributes from routed CE and unrelated DFF declarations."""
from pathlib import Path
import json
import re
from frames import check


def edits(tag, text):
    yield "base", text
    for z in (2, 3):
        tile = "x2y1" if tag == "first" else "x2y2"
        stop = text.index(f"\n\t\tlocation {tile}_{z};")
        start = text.rindex("\n\tinstance ",0,stop)
        block = text[start:stop]
        check("model lslice;" in block and block.count("\t\t\tCEMUX:1\n") == 1, "missing constant")
        prefix = "z"+str(z)
        for tag2, level in (("omit",""),("enable","CE"), ("low","0")):
            new = block.replace("\t\t\tCEMUX:1\n", "\t\t\tCEMUX:"+level+"\n" if level else "")
            yield prefix+tag2, text[:start]+new+text[stop:]
        new = re.sub(r"^\t\t\t(?:CLKMUX|DFFMODE|SRMODE|SRMUX|REG[01]_(?:SD|REGSET)):\w+\n", "", block, flags=re.M)
        yield prefix+"other", text[:start]+new+text[stop:]
        stop = text.index(f"\n\t\tlocation x3y2_{z};")
        start = text.rindex("\n\tinstance ",0,stop)
        block = text[start:stop]
        check("model lslice;" in block and "CEMUX:" not in block, "not inactive")
        token = "\n\t\tattribute\n\t\t{\n"
        check(token in block, "attribute list")
        new = block.replace(token, token+"\t\t\tCEMUX:1\n")
        yield prefix+"add", text[:start]+new+text[stop:]
    yield "restore", text


def main():
    root = Path("/out/enable")
    root.mkdir()
    count = 0
    for tag in ("first", "middle"):
        source = Path("/"+tag+".pnl").read_text()
        text = source[source.index("Pnl Version:"):]
        for label, content in edits(tag,text):
            job = tag+"_"+label
            folder = root/job
            folder.mkdir()
            with (folder/(job+".pnl")).open("x") as f:
                f.write(content)
            with (folder/(job+".adc")).open("xb") as f:
                f.write(Path("/"+tag+".adc").read_bytes())
            count += 1
    print(json.dumps(dict(controls=count)))


if __name__ == "__main__":
    main()
