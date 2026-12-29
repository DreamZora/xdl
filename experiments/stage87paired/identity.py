"""Check the 86e source and binary identity against the pinned build receipt."""
from datetime import datetime

from ..stage72 import require
from ..stage74 import digest
from ..stage83legacy import read
from ..stage87cold.report import SECOND, tools as previous
from ..stage87mixed.__main__ import TOOLS
from . import HERE

SESSION = HERE.parent / "stage86session"


def tools():
    build = SESSION / "build.json"
    require(digest(build) == (HERE / "build.sha256").read_text().strip(),
            "different 86e build receipt")
    receipt = read(build)
    old = read(SECOND / "builds.json")
    require(receipt["patch"] == digest(SESSION / "session.patch")
            and receipt["commit"] == old["commit"]
            and receipt["rustc"].splitlines()[0] == old["rustc"]
            and set(receipt["changed"]) == {
                "src/project.rs", "src/project/connections.rs", "src/vectors.rs"},
            "different source changes")
    compiler = receipt["compiler"]
    require(len(compiler) == 64 and compiler not in {
        *TOOLS.values(), previous(SECOND)["fast"], previous()["fast"]}, "not a joint trial")
    return dict(TOOLS, fast=compiler)


def after_edits(end_window, gate):
    receipt = read(SESSION / "build.json")
    ids = tools()
    expected = dict(A=ids["base"], R=ids["repeat"], B=ids["fast"])
    require(end_window["programs"] == expected and end_window["build"] == receipt,
            "different edit program")
    host = end_window["host"]
    require(host["cpu"] == 12 and datetime.fromisoformat(host["end"]).timestamp()
            < gate["time_ns"] / 1e9, "edit session not finished")
