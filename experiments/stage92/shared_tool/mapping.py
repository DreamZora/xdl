"""Content-checked source references for the stage 92 experiment."""
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.topology.source import locate_line


def map_digest(report):
    """Catch accidental sidecar edits independently of the generated Xumi digest."""
    payload = {k: v for k, v in report.items() if k != "map_sha256"}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def check_map(report):
    if ("declarations" in report or "root_template" in report or "map_sha256" in report):
        if report.get("map_sha256") != map_digest(report):
            raise ValueError("E_STALE: declaration source map changed")


def origin(path: Path, line: int, *, root: Path = Path(".")) -> dict:
    """Resolve a compiler line back to a template and coordinate, checking both sources."""
    report = json.loads(path.with_name(path.name + ".json").read_bytes())
    check_map(report)
    result = locate_line(report, path, line)
    dependencies = {result["template"]}
    if "declarations" in report:
        dependencies.add(report["root_template"])
        dependencies.update(d["source"] for d in report["declarations"])
        if dependencies != report["templates"].keys():
            raise ValueError("E_STALE: declaration dependencies changed")
    for template in sorted(dependencies):
        path = root.resolve() / template
        source = path.resolve()
        if "declarations" in report and source != path:
            raise ValueError(f"E_STALE: declaration path {template} changed")
        if (not source.is_relative_to(root.resolve()) or not source.is_file()
                or report["templates"][template] != sha256(source.read_bytes()).hexdigest()):
            raise ValueError(f"E_STALE: template {template} changed")
    return result
