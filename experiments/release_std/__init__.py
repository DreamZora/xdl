"""Release checks for the unmodified, shipped standard library."""
import json
from hashlib import sha256
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.legacy_release import ROOT
from xumi_tools.coverage import require
from .. import stage75

HERE = Path(__file__).resolve().parent
STABLE = {
    "std.flow.XStored": [{"W": w} for w in range(1, 17)],
    "std.numeric.XExtend": [{"W": w, "E": 3} for w in (8, 16)],
    "std.numeric.XNarrow": [{"W": w, "N": 8} for w in (9, 13)],
}
FOCUS = {
    "std.coding.XMux": "F54 部分未知下标时 valid 可能丢失可确定位。数据与有效位须同时检查",
    "std.coding.XOneHotDecode": "F54 部分未知下标时 valid 可能丢失可确定位。非法地址与未知地址分开",
    "std.bits.XMaskMerge": "等值位遇未知掩码应保持已知。整字 changed 由调用方决定是否用于提交",
    "std.flow.XCutReady": "满槽释放沿仍阻塞输入。不可按单槽的同沿替换合同迁移",
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def inventory():
    contracts = stage75.contracts()
    rows = {}
    for row in (stage75.HERE / "contracts.md").read_text().splitlines():
        if not row.startswith("| `std."):
            continue
        name, _, mode, cost, suite, status = row.strip("| ").split(" | ")
        name = name.strip("`")
        cases = STABLE.get(name, [])
        limit = FOCUS.get(name, status.partition("，")[2])
        if cases:
            limit = ("首次同步复位后，输入已知，空槽可保留旧值" if name.endswith(".XStored")
                     else "仅列出的已知输入参数，默认参数仍试用")
        require(limit and contracts[name][0] == suite, name)
        rows[name] = dict(source=contracts[name][1], timing=mode, structure=cost, evidence=suite,
                          scope=cases, limit=limit, decision="retain" if cases else "trial")
    require(set(rows) == contracts.keys() and STABLE.keys() <= rows.keys(), "missing exports")
    return rows


def files(root):
    """Check every XDL source reached by the shipped catalogs, including private helpers."""
    catalogs = {}
    paths = set()
    for manifest in sorted(stage75.STD.glob("[a-z]*.xdl")):
        entries = [manifest.parent / f for f in re.findall(r'from "([^"]+)"', manifest.read_text())]
        catalogs[manifest.stem] = [f.resolve().relative_to(ROOT) for f in entries]
        paths.update([manifest.relative_to(ROOT), *catalogs[manifest.stem]])
    for rel in sorted(paths):
        path = root / rel
        require(path.resolve() == path and path.is_file() and digest(path) == digest(ROOT / rel),
                f"changed stdlib {rel}")
    return catalogs


def run(cmd, work):
    return subprocess.run(cmd, cwd=work, check=True, capture_output=True, timeout=90).stdout


def resources(compiler, kit):
    entries = inventory()
    groups = files(kit)
    signatures = stage75.check_catalog(compiler, kit)
    original = json.loads((stage75.HERE / "results.json").read_bytes())["public"]["signatures"]
    require(signatures == original, "changed public signature")
    for key, row in entries.items():
        _, group, module = key.split(".")
        top = stage75.sources()[key][0].relative_to(ROOT)
        cli = [compiler, kit / top]
        for path in groups[group]:
            if path != top:
                cli.extend(["--lib", kit / path])
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for fmt in ("sv", "v", "rtlil", "gates"):
                run([*cli, "--emit", fmt, "-o", fmt], work)
                require((work / fmt).stat().st_size > 0, f"empty {key} {fmt}")
            run(["yosys", "-q", "-p", "read_rtlil rtlil; hierarchy -auto-top; synth -flatten -noabc; "
                 "check -assert; tee -o stats.json stat -json"], work)
            data = json.loads((work / "stats.json").read_bytes())
            cells = data["design"]["num_cells_by_type"]
            require(list(data["modules"]) == ["\\" + module] and
                    sum(cells.values()) == data["design"]["num_cells"], key)
            if row["timing"] == "C":
                require(not any(("DFF" in k or "LATCH" in k) for k in cells), key)
            row.update(cells=cells, signature=signatures[key])
    return dict(components=entries, yosys=data["creator"])
