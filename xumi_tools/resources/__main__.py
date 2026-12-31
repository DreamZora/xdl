"""Report Xumi source resources and optional whole-design Yosys measurements as JSON."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from xumi_tools.project import build, resolve
from xumi_tools.project.manifest import library_options
from xumi_tools.project.sources import source_graph
from .difference import checked, compare
from .inventory import TARGETS, digest, inventory
from .synthesis import measure


class Failure(ValueError):
    def __init__(self, code, message, **context):
        super().__init__(message)
        self.code = code
        self.context = context


def assignments(values, convert=str):
    result = {}
    for pair in values:
        key, sep, raw = pair.partition("=")
        if not (sep and key and raw) or key in result:
            raise Failure("E_INPUT", f"invalid or duplicate assignment: {pair}")
        result[key] = convert(raw)
    return result


def executable(name, option):
    path = shutil.which(name)
    if not path:
        raise Failure("E_TOOL", f"executable not found: {name}")
    path = Path(path).resolve()
    version = subprocess.run([path, option], capture_output=True, text=True, timeout=15,
                             check=True).stdout.strip()
    return path, dict(sha256=digest(path.read_bytes()), version=version)


def compile_project(compiler, root, request):
    result = subprocess.run([compiler, "--session-v1"], cwd=root, capture_output=True,
                            input=(json.dumps(request) + "\n").encode(), timeout=120)
    # V1 writes a structured diagnostic AND exits nonzero after a failed request.
    reply = json.loads(result.stdout) if result.stdout else {}
    if reply.get("ok") is False:
        diagnostic = reply["diagnostic"]
        raise Failure(diagnostic["code"], diagnostic["message"], diagnostic=diagnostic)
    if result.returncode:
        raise Failure("E_TOOL", f"Xumi exited with {result.returncode}",
                      stderr=result.stderr.decode(errors="replace"))
    if (reply.get("version") != 1 or reply.get("ok") is not True
            or set(reply["artifacts"]) != set(request["emit"])
            or reply["top"] != reply["artifacts"]["netmap"]["top"]):
        raise Failure("E_TOOL", "invalid Xumi V1 response")
    return reply["artifacts"]


def inputs_for(args, compiler):
    if args.source.endswith(".toml"):
        if args.lib or args.library or args.timing or args.image or args.params:
            raise Failure("E_INPUT", "use either a standalone project manifest or Xumi source options")
        if sys.version_info < (3, 11):
            raise Failure("E_INPUT", "TOML projects require Python 3.11+")

        # Check dependency visibility, lock and declared tests with the project entry point.
        project = resolve(args.source, compiler=compiler)
        records = project.records()
        result = build(args.source, compiler, events=args.events)
        return (project.manifest.parent, project.relative(project.source),
                [project.relative(p) for p in project.libs],
                sorted(project.relative(p) for p in project.timing), project.params, project.image_paths(), result,
                records, project.library_paths())
    if args.events:
        raise Failure("E_INPUT", "--events applies only to declared tests in a project manifest")
    return (Path.cwd(), args.source, sorted(args.lib), sorted(args.timing),
            assignments(args.params, int), assignments(args.image), None, None,
            library_options(args.library))


def generate(args):
    compiler, identity = executable(args.compiler, "--version")
    root, top, libs, timing, params, images, project, records, libraries = inputs_for(args, compiler)
    graph = source_graph(compiler, root, top, libs, libraries)
    sources = {p: (root / p).read_bytes() for p in (graph or [top, *libs])}
    if graph:
        top = next(p for p, row in graph.items() if row.path == (root / top).resolve())
        if any(digest(sources[p]) != row.sha256 for p, row in graph.items()):
            raise Failure("E_CHANGED", "imported source changed before compilation")
    inputs = dict(top=top, sources={p: digest(data) for p, data in sources.items()},
                  params=params, image_files=images,
                  images={n: digest((root / p).read_bytes()) for n, p in images.items()},
                  timing=[dict(file=p, sha256=digest((root / p).read_bytes())) for p in timing])
    request = dict(version=1, top=top, libs=libs, timing=timing, params=params, images=images,
                   emit=["ir", "netmap", *TARGETS])
    if libraries:
        request["libraries"] = libraries
        inputs.update(libraries=libraries, bindings=list(graph.bindings))
    art = compile_project(compiler, root, request)
    if project:
        if any(art[key] != project.artifacts[key] for key in ("ir", "sv", "v")):
            raise Failure("E_CHANGED", "project build differs from resource inputs")
        inputs["project_key"] = project.report["units"][project.report["unit"]]["key"]
    if args.verify_map and digest(json.loads(args.verify_map.read_bytes())) != digest(art["netmap"]):
        raise Failure("E_STALE_MAP", "saved netmap does not match the current project")
    lines = {p: data.decode().splitlines() for p, data in sources.items()}
    report = inventory(art, lines, inputs)
    report.update(compiler=identity, yosys=None, generic={}, device="not_run",
                  sta="not_run", power="not_run")
    if args.synth:
        yosys, report["yosys"] = executable(args.yosys, "-V")
        for t in TARGETS if args.synth == "all" else [args.synth]:
            report["generic"][t] = measure(yosys, t, art, report)
        if digest(yosys.read_bytes()) != report["yosys"]["sha256"]:
            raise Failure("E_CHANGED", "Yosys changed during synthesis")
    report["generic_not_run"] = [t for t in TARGETS if t not in report["generic"]]
    if digest(compiler.read_bytes()) != identity["sha256"]:
        raise Failure("E_CHANGED", "compiler changed during measurement")
    # A long synthesis run can overlap a save. Do not present the old inputs as current.
    if (any(digest((root / p).read_bytes()) != h for p, h in inputs["sources"].items())
            or any(digest((root / p).read_bytes()) != inputs["images"][k] for k, p in images.items())
            or any(digest((root / t["file"]).read_bytes()) != t["sha256"] for t in inputs["timing"])):
        raise Failure("E_CHANGED", "Xumi input changed during measurement")
    if project:
        current = resolve(args.source, compiler=compiler)
        if current.dependencies or current.lockfile.exists():
            current.verify_lock()
        if current.records() != records:
            raise Failure("E_CHANGED", "project changed during measurement")
    if args.compare:
        report["comparison"] = compare(checked(json.loads(args.compare.read_bytes())), report)
    report["report_sha256"] = digest(report)
    if args.verify_report:
        prior = checked(json.loads(args.verify_report.read_bytes()))
        if prior["report_sha256"] != report["report_sha256"]:
            raise Failure("E_STALE_REPORT", "saved resource report differs from a fresh build")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="top .xum source, or xumi.toml (Python 3.11+)")
    parser.add_argument("--compiler", default="target/release/xumi")
    parser.add_argument("--events", action="store_true",
                        help="run declared project tests with explicit clock levels")
    parser.add_argument("--lib", action="append", default=[])
    parser.add_argument("--library", action="append", default=[], metavar="KEY=PATH")
    parser.add_argument("--timing", action="append", default=[])
    parser.add_argument("--image", metavar="NAME=FILE", action="append", default=[])
    parser.add_argument("-P", dest="params", metavar="NAME=NUMBER", action="append", default=[])
    parser.add_argument("--synth", choices=(*TARGETS, "all"), help="run whole-design generic synthesis")
    parser.add_argument("--yosys", default="yosys")
    parser.add_argument("--compare", type=Path, help="include differences from this earlier report")
    parser.add_argument("--verify-map", type=Path, help="require an exact --emit netmap match")
    parser.add_argument("--verify-report", type=Path, help="require an exact report match")
    args = parser.parse_args()
    try:
        report = generate(args)
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError) as exc:
        error = dict(status="failed", code=getattr(exc, "code", "E_RESOURCES"), message=str(exc))
        error.update(getattr(exc, "context", {}))
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
