"""SerialPort holdout acceptance, on disposable copies only."""

from functools import cache
from itertools import islice
import runpy
from types import SimpleNamespace
from pathlib import Path

from .first import answer, edit

HERE = Path(__file__).resolve().parent
HOLDOUT = HERE.parent / "stage86projects/holdout"
TIE = "arb/policy/ResolveTie.xdl"
EVEN = "tx/lib/symbols/Even.xdl"
ROUTE = "arb/lib/broker/Route.xdl"
MANIFEST = "tx/xdl.toml"
ROOTS = 'library_roots = ["lib"]'


@cache
def reference():
    # Load the sealed module without creating a bytecode cache in its directory.
    return SimpleNamespace(**runpy.run_path(str(HOLDOUT / "oracle.py")))


def command(compiler: Path, roots=("arb/lib", "tx/lib")) -> list[Path | str]:
    return [compiler, "SerialPort.xdl", "--lib", "arb/PickCommand.xdl",
            "--lib", "tx/SendCommand.xdl",
            "--library", "broker.priority=arb/policy/index.xdl",
            "--library", "symbols.frame=tx/format/index.xdl",
            *(s for root in roots for s in ("--library-root", root))]


def cases(project: Path, modified: bool) -> dict[str, dict[str, str]]:
    """Each overlay starts from a fresh initial design, never a previous change."""
    if modified:
        changed = answer(project)
        changed["smoke.jsonl"] = reference().encode(islice(reference().vectors("modified"), 28))
        frame = "tx/format/Encode.xdl"
        return {
            "modified": changed,
            "force_a": {**changed, TIE: edit(changed[TIE], "(!a | service)", "!a")},
            "even_b": {**changed, frame: edit(changed[frame], "parity.p ^ odd", "parity.p")},
        }

    def replace(file, before, after):
        return edit((project / file).read_text(), before, after)

    missing = {TIE: replace(TIE, "!a", "!missing")}
    duplicate = {f"tx/extra/symbols/{name}": (project / "tx/lib/symbols" / name).read_text()
                 for name in ("parity.xdl", "Even.xdl")}
    return {
        "tie": {TIE: replace(TIE, "b & !a", "b")},
        "route": {ROUTE: replace(ROUTE, "? b : a", "? a : b")},
        "parity": {EVEN: replace(EVEN, "bit_at(halves, 0)", "!bit_at(halves, 0)")},
        "missing": missing,
        "both": {**missing, EVEN: replace(EVEN, "halves, 0", "missing_tx, 0")},
        "no_root": {MANIFEST: replace(MANIFEST, ROOTS + "\n", "")},
        "ambiguous": {MANIFEST: replace(MANIFEST, ROOTS, 'library_roots = ["lib", "extra"]'),
                      **duplicate},
    }


def apply(project: Path, changes: dict[str, str]):
    for name, text in changes.items():
        dest = project / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)
