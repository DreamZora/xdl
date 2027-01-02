"""Archive identities and edge-only measurements. No subject lamp as a control."""
from pathlib import Path
import json

SOURCES = {"first":"hand_blink/default-7", "later":"hand_blink/default-41", "middle":"hand_blink/runtime-1",
           "other":"hand_blink/default-19", "bottom":"hand_blink/timing-11", "upper":"hand_blink/runtime-41",
           "alternate":"hand_blink/area-1", "gate":"yadan_monitor/timing-41", "top":"yadan_monitor/timing-1"}

EDGES = {
    "first":dict(mi5="x3y1 w1end3 mi5", mi7="x2y1 w1end3 mi7", mi3="x12y8 n1end1 mi3",
                 data="x2y0 s1end3 a0", s6="x6y8 w6end3 s6beg3",
                 m3="x12y8 mi3 slice[1].mi[1]", m7="x2y1 mi7 slice[3].mi[1]",
                 m5="x3y1 mi5 slice[2].mi[1]"),
    "later":dict(ce="x2y0 local5 ce0", w6="x9y2 s6end3 w6beg3", horizontal="x3y2 w6end3 w6beg3"),
    "middle":dict(local="x3y2 fx7 d0", horizontal="x2y2 w6end3 w6beg3", north="x2y1 e6end3 n2beg3"),
    "other":dict(south="x2y3 e6end3 s2beg3", east="x2y3 e6end3 e2beg3"),
    "bottom":dict(long="x3y3 f6 s6beg2"),
    "upper":dict(long="x3y2 q0 s6beg0"),
    "alternate":dict(mi5="x2y1 n1end3 mi5", mi3="x3y2 n1end1 mi3"),
    "gate":dict(input="x26y26 w2end4 e4"),
    "top":dict(input="x36y20 e2mid0 b5"),
}
for z in (2,3):
    EDGES["first"].update({
        f"clock{z}":f"x2y1 clk1 clk_s{z}",
        f"endpoint{z}":f"x2y1 clk_s{z} slice[{z}].clk",
        f"reset{z}":f"x2y1 sr{z} slice[{z}].sr",
        f"source{z}":f"x2y1 local0 sr{z}",
        f"output{z}":f"x2y1 slice[{z}].q[0] q{z*2}",
    })


def controls(label):
    edges = {}
    for key, control in EDGES[label].items():
        tile, a, b = control.split()
        edges[key] = [f"{tile}.{a},{tile}.{b}"]
    return {"base":[]}|edges|{"restore":[]}


def main():
    from probes import skip
    root = Path("/out/arcs")
    root.mkdir()
    jobs = 0
    for tag in SOURCES:
        source = Path("/original", tag+".pnl").read_text()
        text = source[source.index("Pnl Version:"):]
        for edit, lines in controls(tag).items():
            job = tag+"_"+edit
            folder = root/job
            folder.mkdir()
            with (folder/(job+".pnl")).open("x") as f:
                f.write(skip(text, lines))
            with (folder/(job+".adc")).open("xb") as f:
                f.write(Path("/original",tag+".adc").read_bytes())
            jobs += 1
    print(json.dumps(dict(layouts=len(SOURCES), controls=jobs)))


if __name__ == "__main__":
    main()
