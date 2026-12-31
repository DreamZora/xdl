"""Only loaded by a disposable LSP process, never by the baseline editor."""
import gc
import json
from pathlib import Path
import sys
import tracemalloc
from types import FunctionType
from weakref import WeakSet

from xumi_tools.editor.__main__ import main
from xumi_tools.editor.server import Server
from xumi_tools.editor.diagnostics import Workspace
from xumi_tools.editor.text import Document
from xumi_tools.project.manifest import Project
from . import BLOCK


def visit(unit, ordered):
    if unit.name not in ordered:
        for dep in unit.dependencies.values():
            visit(dep, ordered)
        ordered[unit.name] = unit


def flat_units(project):
    ordered = {}
    visit(project, ordered)
    return ordered


def live_objects():
    counts = dict(documents=0, workspaces=0, projects=0, visits=0)
    for obj in gc.get_objects():
        if type(obj) is Document:
            counts["documents"] += 1
        elif type(obj) is Workspace:
            counts["workspaces"] += 1
        elif type(obj) is Project:
            counts["projects"] += 1
        elif type(obj) is FunctionType and obj.__qualname__ == "Project.units.<locals>.visit":
            counts["visits"] += 1
    return counts


def allocations():
    current, peak = tracemalloc.get_traced_memory()
    snap = tracemalloc.take_snapshot()
    top = []
    for stat in snap.statistics("lineno")[:12]:
        frame = stat.traceback[0]
        file = "/".join(Path(frame.filename).parts[-2:])
        top.append([file, frame.lineno, stat.count, stat.size])
    return dict(current=current, peak=peak, top=top)


def install(mode, log):
    handle, changed, create = Server.handle, Document.changed, Workspace.__init__
    units = flat_units if mode == "flat" else Project.units
    old, workspaces = WeakSet(), WeakSet()
    totals = dict(edits=0, workspaces=0, units=0)

    def track_document(self, *args):
        old.add(self)
        totals["edits"] += 1
        return changed(self, *args)

    def track_workspace(self, *args, **kwargs):
        workspaces.add(self)
        totals["workspaces"] += 1
        create(self, *args, **kwargs)

    def track_units(self):
        totals["units"] += 1
        return units(self)

    def dispatch(self, packet):
        result = handle(self, packet)
        if packet.get("method") == "textDocument/didOpen" and len(self.docs) == 3:
            totals.update(edits=0, workspaces=0, units=0)
            if mode == "trace":
                tracemalloc.start()
        elif (packet.get("method") != "textDocument/didChange" or
              totals["edits"] % (BLOCK * 3)):
            return result
        row = dict(round=totals["edits"] // 3, open=len(self.docs), groups=len(self.groups),
                   failures=len(self.issues), calls=totals, old=len(old), remaining=len(workspaces),
                   gc=[s["collections"] for s in gc.get_stats()])
        if mode == "trace":
            row.update(allocations())
        else:
            row.update(live_objects())
        with log.open("a") as fp:
            print(json.dumps(row), file=fp)
        return result

    Server.handle = dispatch
    Document.changed = track_document
    Workspace.__init__ = track_workspace
    Project.units = track_units


if __name__ == "__main__":
    install(sys.argv[1], Path(sys.argv[2]))
    del sys.argv[1:3]
    sys.exit(main())
