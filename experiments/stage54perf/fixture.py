"""Keep the old and new inputs byte-identical within each pair."""
import json
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[1] / "stage51timing" / "Product.xum"
ROOTS = ["first root", "second root"]
PACKAGES = ["first root/bench/exec", "second root/bench/base"]
LIBS = {"bench.exec.ops": PACKAGES[0] + "/ops.xum", "bench.base.ops": PACKAGES[1] + "/ops.xum"}
SHORT, LONG = 8, 4096
EXPR = "umul(x, y)"


def line(obj):
    return json.dumps(obj, separators=(",", ":")).encode()+b"\n"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def stimulus(n, edit=False):
    x = y = p = 0
    for i in range(n):
        a, b = (71*i+13) % 256, (57*i+19) % 256
        rst = int(i % 263 == 0)
        row = dict(inputs=dict(rst=rst, a=a, b=b))
        if i:
            row["before"] = dict(result=p)
        x, y, p = (0, 0, 0) if rst else (a, b, x*y ^ int(edit))
        row["expect"] = dict(result=p)
        yield row


def expected(n, edit=False):
    return [dict(sample=i, before=row.get("before"), after=row["expect"])
            for i, row in enumerate(stimulus(n, edit), 1)] + [
                dict(engine="interpreter", status="ok", checked=n, samples=n)]


def sources(work, imported):
    text = PRODUCT.read_text()
    require(text.count(EXPR) == 1, "expected one product")
    for name, n, edit in [("base", SHORT, False), ("changed", SHORT, True), ("long", LONG, False)]:
        (work / f"{name}.jsonl").write_bytes(b"".join(map(line, stimulus(n, edit))))
    top = work / "Product.xum"
    if not imported:
        top.write_text(text)
        return top
    for i, (name, library) in enumerate(LIBS.items()):
        entry = work / library
        entry.parent.mkdir(parents=True, exist_ok=True)
        module = ("Calculate", "Multiply")[i]
        entry.write_text(f'library Cells {{ export {module} from "{module}.xum" }}\n')
        dep = '\n[dependencies]\n"bench.base"="../../../second root/bench/base"\n' if not i else ''
        (entry.parent / "package.toml").write_text(
            f'schema=1\nname="{name.removesuffix(".ops")}"\nversion="1.0.0"\n'
            f'[files]\nindex="ops.xum"\nbody="{module}.xum"\n[libraries]\nops="index"\n{dep}')
    top.write_text("import bench.exec.ops as Exec\n" + text.replace(
        "next x = a", "inst op = Exec.Calculate(x=x, y=y)\n        next x = a").replace(EXPR, "op.value"))
    (work / PACKAGES[0] / "Calculate.xum").write_text("""import bench.base.ops as Base
module Calculate(in x:uint[8], in y:uint[8], out value:uint[16]) {
    inst u = Base.Multiply(x=x, y=y)
    drive value = u.value
}
""")
    leaf = work / PACKAGES[1] / "Multiply.xum"
    leaf.write_text("""module Multiply(in x:uint[8], in y:uint[8], out value:uint[16]) {
    drive value = umul(x, y)
}
""")
    return leaf


def binding(mode):
    if mode == "plain":
        return {}, []
    if mode == "exact":
        return dict(libraries=LIBS), [v for key, path in LIBS.items() for v in ("--library", f"{key}={path}")]
    if mode == "roots":
        return dict(library_roots=ROOTS), [v for root in ROOTS for v in ("--library-root", root)]
    raise ValueError(mode)


def requests(mode, leaf):
    request, args = binding(mode)
    base = dict(version=1, top="Product.xum", **request)
    text = leaf.read_text()

    def change(expr):
        return {str(leaf): text.replace(EXPR, expr)}

    return args, {
        "cold": dict(base, emit=["sv"]),
        "prime": dict(base, sim="base.jsonl"),
        "error": dict(base, emit=["sv"], overlays=change("unknown_input")),
        "edit": dict(base, emit=["sv"], sim="changed.jsonl", overlays=change(EXPR + " ^ 1")),
        "repeat": dict(base, emit=["sv"], sim="changed.jsonl", overlays=change(EXPR + " ^ 1")),
        "restore": dict(base, emit=["sv"], sim="base.jsonl"),
        "replay": dict(base, sim="long.jsonl", stream_trace=True),
    }
