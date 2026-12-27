"""Optional cross-snapshot lookup. A hint can only address an existing full-key entry."""

from dataclasses import replace
from hashlib import sha256
import json
import subprocess

from .manifest import ProjectError, encoded
from .sources import has_import


def _digest(data):
    return sha256(encoded(data)).hexdigest()


def _active(unit, ir):
    definitions = ir.get("definitions", {unit.top: ir})
    return {(unit.manifest.parent / node["source"]).resolve() for node in definitions.values()}


def _standalone(compiler, path):
    # Some valid members require a library context or parameters. No speculative
    # diagnostic may escape: the regular unit build decides those cases.
    try:
        reply = subprocess.run([compiler, path.name, "--emit", "ir"], cwd=path.parent,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        return reply.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class Hints:
    """Use previous unused-file digests to reconstruct a *full* prior input key."""

    def __init__(self, unit, cache, compiler, checked):
        self.unit = unit
        self.compiler = compiler
        self.checked = checked
        packages = unit.units().values()
        # Exclude every other file role, including tests, targets and images.
        reserved = {p for pkg in packages for p in replace(pkg, local_imports=()).files()}
        self.members = {unit.relative(s.path): s for pkg in packages for s in pkg.local_imports
                        if s.kind == "module" and s.path not in reserved}
        # A single hint per layout. Collisions or eviction can only cost a miss.
        layout = _digest([unit.name, unit.top, sorted(self.members)])
        self.path = cache / "unused-v1" / (layout + ".json")
        self.previous = self._read() if self.members and self.path.exists() else {}

    def _read(self):
        try:
            data = json.loads(self.path.read_bytes())
            hints = data["unused"]
            if (not isinstance(hints, dict) or not hints.keys() <= self.members.keys()
                    or any(not isinstance(v, str) for v in hints.values())
                    or data["sha256"] != _digest([self.path.stem, hints])):
                raise ValueError("invalid hints or checksum")
            return hints
        except (KeyError, TypeError, ValueError) as error:
            raise ProjectError("E_CACHE", f"{self.path}: invalid cache hints: {error}") from error

    def alternate(self, records):
        """Restore only the previous module bytes in the lookup, never in the lock."""
        self.changed = {p for p, old in self.previous.items() if self.members[p].sha256 != old}
        if not self.changed:
            return None
        return {name: dict(record, sha256={p: self.previous.get(p, digest)
                                          for p, digest in record["sha256"].items()})
                for name, record in records.items()}

    def accepts(self, ir):
        active = _active(self.unit, ir)
        for p in sorted(self.changed):
            path = self.members[p].path
            if path in active or has_import(path):
                return False
            if path not in self.checked:
                self.checked[path] = _standalone(self.compiler, path)
            if not self.checked[path]:
                return False
        return True

    def remember(self, ir, pending):
        if not self.members:
            return
        active = _active(self.unit, ir)
        hints = {p: s.sha256 for p, s in self.members.items()
                 if s.path not in active and not has_import(s.path)}
        if hints != self.previous:
            pending[self.path] = encoded(dict(unused=hints, sha256=_digest([self.path.stem, hints])))
