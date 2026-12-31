"""The same Mac2 composition, with a local source library and a logical binding."""
import json

from xumi_tools.project import build
from xumi_tools.wiring.check import verify
from ..axi_lite.replay import simulation
from ..stage7a.runner import invoke
from ..stage7d.measure import digest
from .artifacts import FORMATS, emit, ignore_spans
from .cases import intent
from .groups import verify_shape


def imported(work, compiler, fixture, wires, baseline):
    # Keep both members unchanged. Mul8 is visible only to Mac1 in this library.
    catalog = work / "math.xum"
    catalog.write_text('library Arithmetic {\n    export Mac1 from "Mac1.xum"\n'
                       '    private Mul8 from "Mul8.xum"\n}\n')
    path = work / "Mac2.xum"
    source = path.read_text()
    report = {}
    for mode, header, alias, prefix, flags in (
        ("path", 'import Arithmetic from "math.xum"', "Arithmetic", "Arithmetic$$", []),
        ("key", "import common.math as M", "M", "common$math$$", ["--library", "common.math=math.xum"]),
    ):
        path.write_text(header + "\n" + source.replace(" = Mac1(", f" = {alias}.Mac1("))
        command = [compiler, path.name, *flags]
        ir, mapping = emit(work, command, "ir"), emit(work, command, "map")
        if mapping["paths"] != {"Mac2": "Mac2", **{
                "Mac2." + site + part: prefix + module
                for site in ("first", "second") for part, module in (("", "Mac1"), (".mul", "Mul8"))}}:
            raise ValueError(f"{mode}: incorrect library paths")
        verify_shape(wires, ir, mapping)
        verify(intent("Mac2"), {}, ir, mapping)
        if simulation(work, command, "interpreter", fixture.vectors) != baseline:
            raise ValueError(f"{mode}: differing output")
        canonical = {fmt: emit(work, command, fmt).replace(prefix, "") for fmt in FORMATS}
        canonical["ir"] = json.loads(json.dumps(ignore_spans(ir)).replace(prefix, ""))
        if mode == "path":
            legacy = canonical
        elif canonical != legacy:
            raise ValueError("path versus logical library output changed")
        report[mode] = dict(paths=mapping["paths"], top=digest(path), samples=len(fixture.vectors))

    sources = emit(work, command, "sources")
    binding, = sources["bindings"]
    if (binding["key"], binding["local"], binding["library"], binding["path"]) != (
            "common.math", "M", "Arithmetic", "math.xum"):
        raise ValueError("missing local alias")
    members = {f["name"]: f["public"] for f in sources["files"] if f.get("key") and f["kind"] == "module"}
    if members != {"Mac1": True, "Mul8": False}:
        raise ValueError("bad library visibility")
    report["binding"] = binding
    healthy = path.read_text()
    for key, cmd, text, marker in (
        ("unbound", command[:2], healthy, "E_IMPORT:"),
        ("private", command, healthy.replace("M.Mac1", "M.Mul8", 1), "E_VISIBILITY:"),
    ):
        path.write_text(text)
        error = invoke(work, cmd, "--emit", "ir")
        if error.returncode != 1 or error.stdout or marker not in error.stderr:
            raise ValueError(f"expected {marker}, got {error.stderr}")
        report[key] = error.stderr.strip()
    path.write_text(healthy)
    if emit(work, command, "ir") != ir or simulation(work, command, "interpreter", fixture.vectors) != baseline:
        raise ValueError("failed to restore logical import")
    manifest = work / "xumi.toml"
    manifest.write_text('version = 1\ntop = "Mac2"\nsource = "Mac2.xum"\n'
                        '[libraries]\n"common.math" = "math.xum"\n[tests]\nchain = "vectors.jsonl"\n')
    cold = build(manifest, compiler, write_lock=True)
    locked = build(manifest, compiler, locked=True)
    if cold != locked or locked.artifacts["ir"] != ir:
        raise ValueError("locked project did not reproduce the standalone IR")
    trace = locked.report["units"]["@root"]["traces"]["chain"]
    if trace["checked"] != len(fixture.vectors):
        raise ValueError("incomplete locked trace")
    report["manifest"] = dict(lock=digest(work / "xumi.lock"), trace=trace)
    return report
