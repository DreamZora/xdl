"""Compare the current catalog and public source contracts to measured behavior."""

from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys

from xumi_tools.catalog import bindings, select

from ..legacy_release import ROOT as V1

from ..rtl_map.audit import require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STANDARD = V1 / "xdl_tools/catalog/std.toml"
STD = V1 / "stdlib/std"
SUITES = ("stage13", "stage22", "stage46a", "stage46b", "stage46c", "stage46d",
          "stage46e", "stage46g", "stage46h", "stage46i", "stage48e", "stage62flow")


def fingerprint(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def sources():
    """Check the published header as text as well as the compiler's default signature."""
    result = {}
    for manifest in sorted(STD.glob("[a-z]*.xdl")):
        exports = re.findall(r'export (\w+) from "([^"]+)"', manifest.read_text())
        for name, filename in exports:
            path = (STD / filename).resolve()
            public = f"std.{manifest.stem}.{name}"
            header = path.read_text().split("module ", 1)[1].split("{", 1)[0]
            header = " ".join(header.split())
            require(header.startswith(name) and public not in result and "|" not in header, public)
            result[public] = (path, header)
    return result


def contracts(source=None):
    inventory = sources()
    rows = {}
    source = source or (HERE / "contracts.md").read_text()
    for row in source.splitlines():
        if not row.startswith("| `std."):
            continue
        key, header, timing, behavior, suite, status = row.strip("| ").split(" | ")
        key = key.strip("`")
        require(key in inventory and key not in rows, f"unexpected or duplicate contract {key}")
        path, expected = inventory[key]
        require(header == f"`{expected}`", f"stale declaration {key}")
        require(timing in ("C", "S", "L", "A") and behavior and status, f"empty contract {key}")
        require(suite in SUITES and suite not in ("stage46g", "stage62flow"), f"no suite {key}")
        require(status.startswith("稳定" if key == "std.flow.XStored" else "试用"), key)
        rows[key] = (suite, sha256(path.read_bytes()).hexdigest())
    require(set(inventory) == set(rows) and len(rows) == 45, "incomplete contracts")
    require(len({key.rsplit(".", 1)[0] for key in rows}) == 14, "unexpected library count")
    return rows


def check_catalog(compiler, kit_root=None):
    cmd = [sys.executable, "-m", "xumi_tools", "catalog", "check", "--catalog", STANDARD,
           "--compiler", compiler, "--json"]
    result = json.loads(subprocess.check_output(cmd, cwd=ROOT, timeout=60))
    checked = {name: stamp for name, (_, stamp) in contracts().items()}
    require(result["checked"] == checked, "catalog disagrees with source digests")
    # The CLI returns source digests. Compare actual compiled signatures separately.
    mapping = bindings([STANDARD], [])
    if kit_root is not None:
        mapping = {k: kit_root / path.resolve().relative_to(V1) for k, path in mapping.items()}
    with select(compiler, mapping, []) as chosen:
        require(set(chosen.public) == set(checked), "different exports")
        result = {}
        files = sources()
        for name in sorted(checked):
            signature = chosen.signature(name)["signature"]
            relative = files[name][0].relative_to(V1)
            require(Path(signature["source"]).resolve() == (kit_root or V1) / relative,
                    f"wrong implementation path for {name}")
            signature["source"] = str(relative)
            result[name] = fingerprint(signature)
        return result
