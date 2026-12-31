"""Replay the UART edit sequence through one JSONL process and fresh CLI builds."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage7a.runner import check_hierarchy, invoke
from ..stage7a.session import compare, request
from .frozen import FIFO as FIFO_PATH
from .oracle import snapshots


TOP = "UartTx"
FIFO = "Fifo2$W$8"
HIERARCHY = {TOP: {"queue": FIFO}, FIFO: {}}
# DIV specializes the top. Moving its source or changing its logic also leaves
# the eight-bit FIFO unchanged, including its original source locations.
REBUILT = {
    "base": {TOP, FIFO}, "unchanged": set(), "divider": {TOP},
    "comment": {TOP}, "fault": {TOP}, "repair": {TOP},
}


def check_cache(row, rebuilt):
    if row.get("ok") is not True or row.get("top") != TOP:
        raise ValueError(f"UART session failed: {row.get('error', 'missing UartTx')}")
    for key, expected in (("rebuilt", rebuilt), ("reused", HIERARCHY.keys() - rebuilt)):
        actual = row.get(key)
        if not isinstance(actual, list) or sorted(actual) != sorted(expected):
            raise ValueError(f"expected {key} {sorted(expected)}, got {actual}")
    if row.get("timing_rebound") is not bool(rebuilt):
        raise ValueError("stale timing cache decision")


def check_sources(snapshot, artifacts):
    definitions = artifacts["ir"]["definitions"]
    check_hierarchy(definitions, HIERARCHY)
    top = definitions[TOP]
    signature = artifacts["signature"]
    if (top["source"] != "UartTx.xum" or top["signature"] != signature
            or top["parameters"] != {"DIV": snapshot.div}
            or signature["parameters"] != top["parameters"]):
        raise ValueError(f"{snapshot.name}: stale UART signature or divider")
    lines = snapshot.source.splitlines()
    for name, loc in ((TOP, top["at"]), ("queue", top["instances"]["queue"]["at"])):
        line, column = loc["line"], loc["column"]
        if (not 1 <= line <= len(lines)
                or lines[line - 1][column - 1:loc["end_column"] - 1] != name):
            raise ValueError(f"{snapshot.name}: stale {name} IR span")
        marker = f"UartTx.xum:{line}:{column}" if name == TOP else f"{line}:{column}"
        prefix = f"module {TOP}(" if name == TOP else f"{FIFO} queue("
        for mode in ("sv", "v"):
            hits = [s for s in artifacts[mode].splitlines() if s.strip().startswith(prefix)]
            if len(hits) != 1 or not hits[0].endswith(f"// xumi:{marker}"):
                raise ValueError(f"{snapshot.name}: stale {name} source in {mode}")


def edits(process, command, work, replay):
    results = {}
    summary = []
    comparisons = 0
    for name, snapshot in zip(REBUILT, snapshots(), strict=True):
        if name != snapshot.name:
            raise ValueError(f"expected {name} edit, got {snapshot.name}")
        (work / "UartTx.xum").write_text(snapshot.source)
        artifacts = {}
        modes = ["sv", "v", "ir", "signature"]
        if name in ("divider", "comment"):
            modes += ["plain_sv", "plain_v"]
        for index, key in enumerate(modes):
            mode = key.removeprefix("plain_")
            plain = key != mode
            row = request(process, {"DIV": snapshot.div}, mode, no_source_comments=plain)
            clean = invoke(work, command, "-P", f"DIV={snapshot.div}", "--emit", mode,
                           *(["--no-source-comments"] if plain else []))
            compare(row, clean, mode, ())
            check_cache(row, REBUILT[name] if index == 0 else set())
            if index == 0:
                summary.append(dict(edit=name, div=snapshot.div, rebuilt=row["rebuilt"],
                                    reused=row["reused"]))
            artifacts[key] = row[mode]
            comparisons += 1
        check_sources(snapshot, artifacts)
        if name == "unchanged" and artifacts != results["base"]:
            raise ValueError("unchanged UART edit changed an artifact")
        if name == "comment":
            for mode in ("plain_sv", "plain_v"):
                if "// xumi:" in artifacts[mode] or artifacts[mode] != results["divider"][mode]:
                    raise ValueError(f"comment edit changed {mode}")
        if name == "repair" and any(v != results["comment"][k] for k, v in artifacts.items()):
            raise ValueError("UART repair did not restore pre-fault artifacts")
        replay(work, snapshot, {mode: artifacts[mode] for mode in ("sv", "v")})
        results[name] = artifacts
    return dict(cold_comparisons=comparisons, edits=summary)


def verify(compiler: Path, replay):
    with TemporaryDirectory() as directory:
        work = Path(directory)
        (work / "Fifo2.xum").write_text(FIFO_PATH.read_text())
        command = [compiler.resolve(), "UartTx.xum", "--lib", "Fifo2.xum"]
        with subprocess.Popen([*command, "--session"], cwd=work, env={"PATH": ""},
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            try:
                summary = edits(process, command, work, replay)
                stdout, stderr = process.communicate(timeout=15)
                if process.returncode or stdout or stderr:
                    raise ValueError(f"UART session exit {process.returncode}: "
                                     f"{stdout[:100]!r} {stderr[:100]!r}")
                return summary
            finally:
                if process.poll() is None:
                    process.kill()
