"""Migrate only the root of the stage-102 tensor. Keep its physical pins and logic."""
from ...stage102.tensor.project import HERE, prepare
from ...stage78lang import require

ORIGINAL = (HERE / "design/engine.xum").read_text()
TOP = "engine.xum"
ROOTS = ["grid", "spill", "stdlib"]
PRODUCT = "grid/tensor/product.xum"

HEADER = """              const R = B * U,
              const X = $ceil_div(N, C),
              const Y = $ceil_div(M, R),
              const D = Y * N,
              const AW = $uint_bits(D - 1)]("""

LOCAL = """    const HR = M - (Y - 1) * R
    const HC = N - (X - 1) * C"""

FUNCTION = """    const fn tail_count(extent: pos, span: pos) -> pos {
        let full = $floor_div(extent, span)
        let rest = extent - full * span
        return rest == 0 ? span : rest
    }
    const HR = tail_count(M, R)
    const HC = tail_count(N, C)"""


def source(version):
    if version == "original":
        return ORIGINAL
    require(version in ("derived", "function"), version)
    # Both migrated forms derive the block counts instead of accepting and
    # validating them as external inputs. Only the tail calculation differs.
    left = ORIGINAL.index("              X: pos")
    right = ORIGINAL.index("\n    in clk", left)
    body = ORIGINAL.index(") where X", right)
    end = ORIGINAL.index("    const V", body)
    require(LOCAL in ORIGINAL[body:end], "tail formula changed")
    ports = ORIGINAL[right:body].replace("bits(Y * N - 1)", "AW")
    require(ports.count("uint[AW]") == 2, "address interfaces changed")
    rest = ORIGINAL[end:].replace("bits(D - 1)", "AW").replace("bits(", "$uint_bits(")
    rules = LOCAL if version == "derived" else FUNCTION
    return ORIGINAL[:left] + HEADER + ports + ") {\n" + rules + "\n" + rest


def parameters(job, version):
    values = job.params
    if version != "original":
        del values["X"], values["Y"]
    return values


def materialize(work, compiler, job, version):
    args = prepare(work, str(compiler), job)
    (work / TOP).write_text(source(version))
    if version != "original":
        args = args[:args.index("-P")]
        for key, value in parameters(job, version).items():
            args.extend(["-P", f"{key}={value}"])
    return args
