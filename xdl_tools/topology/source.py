"""Source-map sidecar for generated XDL, with one-based source line numbers."""

from hashlib import sha256
from inspect import currentframe
import json
from pathlib import Path


class Source:
    """Accumulate complete XDL lines, recording the Python call site of each block."""

    def __init__(self):
        self._lines = []
        self._spans = []
        self._keys = set()
        self._templates = {}

    def emit(self, text: str, role: str, *coordinate: int):
        if any(type(i) is not int or i < 0 for i in coordinate):
            raise ValueError(f"E_INDEX: expected static coordinates, got {coordinate!r}")
        lines = text.splitlines()
        if not lines or not isinstance(role, str) or not role.strip():
            raise ValueError("E_ORIGIN: expected XDL text and origin role")
        if (role, coordinate) in self._keys:
            raise ValueError(f"E_DUPLICATE: already emitted {role}{coordinate}")
        frame = currentframe().f_back
        try:
            path, lineno = Path(frame.f_code.co_filename).resolve(), frame.f_lineno
        finally:
            del frame
        if path not in self._templates:
            self._templates[path] = sha256(path.read_bytes()).hexdigest()
        start = len(self._lines) + 1
        self._keys.add((role, coordinate))
        self._lines.extend(lines)
        self._spans.append(dict(start=start, end=len(self._lines), role=role,
                                coordinate=list(coordinate), template=path, line=lineno))

    def render(self) -> str:
        return "".join(line + "\n" for line in self._lines)

    def write(self, path: Path, *, root: Path = Path(".")):
        """Store template paths relative to the project root, independent of the build dir."""
        root = root.resolve()
        paths = {file: file.relative_to(root).as_posix() for file in self._templates}
        data = self.render().encode()
        report = dict(version=1, file=path.name, sha256=sha256(data).hexdigest(),
                      templates={paths[p]: digest for p, digest in self._templates.items()},
                      spans=[s | dict(template=paths[s["template"]]) for s in self._spans])
        path.write_bytes(data)
        path.with_name(path.name + ".json").write_text(json.dumps(report, indent=2) + "\n")


def map_digest(report):
    """Catch accidental sidecar edits independently of the generated XDL digest."""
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
    if (report["version"] != 1 or report["file"] != path.name
            or report["sha256"] != sha256(path.read_bytes()).hexdigest()):
        raise ValueError(f"E_STALE: generated file {path} changed")
    if type(line) is not int or line <= 0:
        raise ValueError(f"E_ORIGIN: expected a positive line, got {line!r}")
    matches = [s for s in report["spans"] if s["start"] <= line <= s["end"]]
    if len(matches) != 1:
        raise ValueError(f"E_ORIGIN: {path}:{line} expected one origin, got {len(matches)}")
    result = matches[0]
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
