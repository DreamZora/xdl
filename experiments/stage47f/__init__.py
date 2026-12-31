"""Materialize the checked-in twin pipeline or an isolated alternative."""
import json
from pathlib import Path
import shutil

from experiments.legacy_release import ROOT as V1
from .traffic import rows

HERE = Path(__file__).resolve().parent
EXAMPLE = V1/"examples/stage47f"
MODES = ("user", "std", "inline", "swap")
WIDTHS = (8, 5)
LANES = (("Left", "A"), ("Right", "B"))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def libraries(mode):
    require(mode in MODES, mode)
    result = {"std.queues": "std/queues.xum"}
    if mode != "inline":
        result["std.coding"] = "std/coding.xum"
    if mode in ("user", "swap"):
        result["acme.codec"] = ("alt" if mode == "swap" else "codec") + "/library.xum"
    return result


def command(compiler, mode):
    args = [compiler, "Twin.xum", "--lib", "left/Left.xum", "--lib", "right/Right.xum"]
    for key, path in libraries(mode).items():
        args.extend(["--library", key+"="+path])
    return tuple(args)


def expression(arg, width):
    """A single, fully expanded expression for this particular unsigned transform."""
    return f"{arg} ^ slice(cat(bit_at({arg}, 0) & 0, {arg}), {width}, 1)"


def direct(name, alias, inline):
    original = (EXAMPLE/name.lower()/(name+".xum")).read_text()
    header = original[original.index("module"):original.index("        inst first")]
    lines = [f"import std.queues as Q{alias}"]
    if not inline:
        lines.append(f"import std.coding as {alias}")
    lines.append(header.rstrip())
    outputs = {}
    for site, width, arg in (("first", 8, "x"), ("again", 8, "x"), ("small", 5, "slice(x, 4, 0)")):
        if inline:
            lines.append(f"        let {site} = {expression(arg, width)}")
            outputs[site] = site
        else:
            lines.append(f"        inst {site} = {alias}.XBinaryToGray[W = {width}](binary = {arg})")
            outputs[site] = site+".gray"
    lines.append(f"""        inst hold = Q{alias}.XDelay[W = 8, N = 2](clk = clk, rst = rst, advance = advance,
            valid_in = valid, data_in = {outputs['first']})
        drive code = {outputs['first']}
        drive copy = {outputs['again']}
        drive prefix = {outputs['small']}
        drive done = hold.valid_out
        drive saved = hold.data_out
    }}
}}""")
    return "\n".join(lines)+"\n"


def configure(work, mode):
    lib = libraries(mode)
    for name, alias in LANES:
        rel = name.lower()
        body = ((EXAMPLE/rel/(name+".xum")).read_text() if mode in ("user", "swap")
                else direct(name, alias, mode == "inline"))
        (work/rel/(name+".xum")).write_text(body)
        head = (EXAMPLE/rel/"xumi.toml").read_text().split("[libraries]")[0]
        entries = "".join(f'"{key}" = "../{path}"\n' for key, path in lib.items())
        (work/rel/"xumi.toml").write_text(head+"[libraries]\n"+entries)
    with (work/"rows.jsonl").open("w") as f:
        for row in rows(mode):
            print(json.dumps(row, separators=(",", ":")), file=f)


def prepare(work, mode):
    shutil.copytree(EXAMPLE, work, ignore=shutil.ignore_patterns("xumi.lock"))
    shutil.copytree(V1/"stdlib/std", work/"std")
    shutil.copytree(work/"codec", work/"alt")
    alternate = work/"alt/Encoder.xum"
    alternate.write_text(alternate.read_text().replace("= gray.gray", "= gray.gray ^ ((x & 0) -% 1)"))
    configure(work, mode)
    manifest = work/"xumi.toml"
    with manifest.open("a") as f:
        f.write('\n[tests]\nstream = "rows.jsonl"\n')
    return manifest
