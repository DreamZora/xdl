"""Trace an actual logical call through two bound RTL files."""

from . import CWD, TOP, digest, require

PINS = dict(CK="clk", CLR="rst", SAVE="update", D="value", Q="q")


def text_at(text, span):
    return text.splitlines()[span["line"]-1][span["column"]-1:span["end_column"]-1]


def inspect(project, report, outputs):
    site, = report["instances"].values()
    part = report["definitions"][site["definition"]]
    pins = part["pins"]
    require(site["physical"] == "FrameCheck.verdict.physical" and site["binding"] == "lab.status.flag"
            and pins == PINS and report["physical_verification"] == "not_run", "physical contract")
    require(part["source"] == CWD+"/status/HeldBit.xdl" and
            text_at((project/"status/HeldBit.xdl").read_text(), part["at"]) == "HeldBit", "declaration")
    top = (project/TOP).read_text()
    require(site["source"] == TOP and text_at(top, site["call"]) == "verdict", "XDL instance")
    require(set(site["connections"]) == set(site["bound_connections"]) == set(pins.values()), "ports")
    for key, pin in site["connections"].items():
        require(text_at(top, pin["source"]) == ("verdict" if key == "q" else key), "formal")
        if key != "q":
            value = text_at(top, pin["actual"])
            require(value == dict(clk="clk", rst="rst", update="final_word", value="mismatch")[key], "actual")
    coordinates = {}
    for lang, row in (("v", "rtl_line"), ("sv", "sv_line")):
        logical, bound = [project/"build"/f"{view}.{lang}" for view in ("logical", "bound")]
        require(logical.read_text() == outputs[lang] and digest(logical) ==
                outputs["map"]["outputs"][lang]["sha256"], "logical map")
        require(digest(bound) == report["sha256"][bound.name], "bound checksum")
        actual = bound.read_text().splitlines()[site[row]-1]
        require(part[row] == site[row] and "StatusCell physical(" in actual and
                all(f".{key}({port})" in actual for key, port in pins.items()), "physical pins")
        lines = {"cell": site[row]}
        for label, file, field in (("logical", logical, "connections"), ("bound", bound, "bound_connections")):
            content = file.read_text()
            for key, port in site[field].items():
                pos = port[lang]
                require(text_at(content, pos) == key == pos["name"], f"{label} port {key}")
                require(lines.setdefault(label, pos["line"]) == pos["line"], "caller row mismatch")
            call = content.splitlines()[lines[label]-1]
            require(" verdict(" in call and "// xdl:19:14" in call, "caller comment")
        require(lines["logical"] != lines["bound"], "missing location shift")
        coordinates[lang] = lines
    return coordinates
