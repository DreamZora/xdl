"""Two M sites, first alone and then under direct and paired local sampling."""
import json
from pathlib import Path
from frames import check


def plans():
    for group, tile in (("training","x1y56"), ("test","x38y4")):
        for z in ("0","1"):
            tag = group+"_z"+z
            source = Path("/"+tag+".pnl").read_text()
            base = source[source.index("Pnl Version:"):]
            check(base.count("model mslice;")==1 and "location "+tile+"_"+z+";" in base, "control site")
            check(base.count("MSFXMUX:OFF")==base.count("REG0_SD:MI")==1, "baseline controls")
            for label, value, selector in (("base","OFF","MI"), ("on","ON","MI"), ("f","OFF","F"),
                                           ("fx","OFF","FX"), ("both","ON","FX"), ("restore","OFF","MI")):
                text = base.replace("MSFXMUX:OFF","MSFXMUX:"+value).replace("REG0_SD:MI","REG0_SD:"+selector)
                yield tag, tile, z, label, text


def main():
    count = 0
    for tag, _, _, label, text in plans():
        name = tag+"_"+label
        dest = Path("/out",name)
        dest.mkdir()
        with (dest/(name+".pnl")).open("x") as dst:
            dst.write(text)
        with (dest/(name+".adc")).open("xb") as dst:
            dst.write(Path("/"+tag+".adc").read_bytes())
        count += 1
    print(json.dumps(dict(cases=count)))


if __name__ == "__main__":
    main()
