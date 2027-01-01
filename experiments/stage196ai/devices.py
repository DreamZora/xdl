"""Dispatch and native assessment for D1–D6, including edits and reversals."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tomllib

from .device_cases import PARTS, PUBLIC, HIDDEN, OLD, board, connections, fixed, render, tasks
from .device_readback import designated_fault, physical_report, readback
from .host.transport import unique
from .native import Native


def prompt(name, with_board):
    part = PARTS[name]
    lines = [
        part.title,
        "只改 device.toml 中 # BEGIN EDIT 标记行之后的逻辑模式、站点和开关；标记和前文逐字保留。"
        + ("另改 pins.json 的 pins，保持型号和封装。" if with_board else "板接线只读。"),
        "实际接线：" + "，".join(f"{p}→{k}" for p, k in part.pins.items()) + "。"
        "板要列全端口；裁剪设计只取该设计需要的端口。",
        "每个物理位置独占一个资源。用 schema 2 role=logic 和单个 table 节点。"
        "按下述物理 u、v 顺序用 u+2v 查四行，列出的是绝对位号（base + offsets）。"
        "逻辑 inputs 的顺序另列；table 的 address 仍以物理 u 为低位。",
    ]
    for i, t in enumerate(part.tables):
        u, v, q = t.pins
        mode = t.mode if name != "D6" else "共用模式"
        lines.append(f"位置 {i}（资源 seat{i}），{mode}：物理脚 {u},{v},{q} 分别连 "
                     f"t{i}_u,t{i}_v,t{i}_q。前两脚输入，末脚输出。inputs 顺序 "
                     f"{[v, u] if t.reverse else [u, v]}，行位号 {list(t.rows)}。")
        for src, dst, delay, bits in connections(part, i):
            setting = "，".join(f"位 {b} 写 {int(value)}" for b, value in bits.items()) or "常通，writes=[]"
            lines.append(f"  {src} → {dst}：{delay} ps，{setting}。")
    lines.extend([
        "站点和开关名自定，坐标仅用于摆放提示。同位写入必须一致，备用位不作控制，"
        "保留所有原方向和极性。所有表脚 u、v 到输出分别有 90、130 ps 组合弧；"
        "焊盘与开关合计 40 ps，最长路径预算 800 ps。不加状态，不改编码和复位。",
        "公开设计见 more public。也要支持同一布线的其他二输入真值。按实际镜像和引脚逐行检查，"
        "包括声明一致性和恢复。格式可补读 device-description.md 和 example.toml。",
    ])
    return "\n".join(lines)


def material(exe, task):
    part = PARTS[task.name]
    with Native(exe) as n:
        (n.root / "device.toml").write_text(task.start["device.toml"])
        data = tomllib.loads(task.start["device.toml"])
        selectors = []
        for site in data["sites"]:
            if "pad" not in site or len(data["sites"]) == len(part.pins):
                selectors.extend(["--site", site["name"]])
        for bit in range(data["bits"]):
            selectors.extend(["--bit", str(bit)])
        call = n.run("device", "inspect", ".", *selectors)
        if call.returncode:
            raise ValueError(f"cannot inspect starter: {call.stderr}")
        items = json.loads(call.stdout)["matches"]
        summary = [item for item in items if "site" in item or item["owners"] or item["default"]]
        context = "原稿 device inspect 的站点、默认置一位和已分配位：\n" + "\n".join(
            json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in summary)
        example = Path(__file__).resolve().parent.parent / "stage184/description/device.toml"
        extra = {"example.toml": example.read_text()}
        if "pins.json" not in task.start:
            extra["pins.json"] = board(part, part.pins)
        return dict(prompt=prompt(task.name, "pins.json" in task.start), inputs=PUBLIC[task.name].source,
                    context=context, tools=n.tools, extra=extra)


def logic_records(data):
    modes = {k: v for k, v in data["modes"].items() if k not in ("receive", "emit")}
    sites = [s for s in data["sites"] if "pad" not in s]
    return modes, sites, data.get("switches", [])


def complete_description(part, data, pins):
    """Check unexercised rows, terminal roles and unused branches from the original declarations."""
    if pins != part.pins:
        return "board.pins"
    modes, sites, switches = logic_records(data)
    edges = {(a, b): (d, w) for i in range(len(part.tables)) for a, b, d, w in connections(part, i)}
    if len(switches) != len(edges):
        return "edge.count"
    for s in switches:
        edge = (s["from"], s["to"])
        if s.get("invert") or edges.pop(edge, None) != (s.get("delay_ps"), {
                w["bit"]: w["value"] for w in s["writes"]}):
            return "edge.wiring"
    if len(modes) != len(set(t.mode for t in part.tables)) or len(sites) != len(part.tables):
        return "logic.inventory"
    for i, table in enumerate(part.tables):
        site = next((s for s in sites if s["resources"] == [f"seat{i}"]), None)
        if not site or (part.part != "foil_t3" and site["mode"] != table.mode):
            return "logic.identity"
        u, v, q = table.pins
        if site["pins"] != {u: f"t{i}_u", v: f"t{i}_v", q: f"t{i}_q"} or site.get("writes"):
            return "logic.pins"
        mode = modes[site["mode"]]
        if (mode["role"] != "logic" or mode["output"] != q or set(mode["inputs"]) != {u, v}
                or len(mode["nodes"]) != 1 or mode["nodes"][0]["op"] != "table"):
            return "logic.template"
        arcs = [(a["kind"], a["from"], a["to"], a["delay_ps"]) for a in mode.get("arcs", [])]
        if sorted(arcs) != sorted([("comb", u, q, 90), ("comb", v, q, 130)]):
            return "logic.arcs"
        node = mode["nodes"][0]
        offsets = node.get("offsets")
        if not offsets or sorted(node["address"]) != sorted([u, v]):
            return "logic.address"
        rows = [site["base"] + off for off in offsets]
        if node["address"][0] == v:
            rows[1], rows[2] = rows[2], rows[1]
        if tuple(rows) != table.rows:
            return "logic.rows"
    return None


class Rejected(Exception):
    """A controlled rejection of a candidate input, not an unavailable runtime."""


class Assessment:
    def __init__(self, n, task, index):
        self.n, self.task, self.index = n, task, index
        self.part = PARTS[task.name]
        self.row = dict(scope=True, syntax=None, compiled=False, ok=False, error="", failures=[],
                        tools=n.tools, deliveries=[], rejected=[])

    def fail(self, label, reason):
        if label not in self.row["failures"]:
            self.row["failures"].append(label)
        if not self.row["error"]:
            self.row["error"] = reason

    def call(self, *args, reject=None):
        p = self.n.run(*args)
        if reject is not None:
            out = self.n.root / args[-1]
            if not p.returncode or reject not in p.stderr or out.exists():
                self.fail("rejection." + reject, f"拒绝或原子交付不符：{p.stderr[:500]}")
            else:
                self.row["rejected"].append(p.stderr.strip())
            return
        if p.returncode:
            raise Rejected(p.stderr.strip() or p.stdout.strip())
        return json.loads(p.stdout)

    def deliver(self, design, label, device="named", *, part=None, same=None, locked=False,
                reject=None, wrong_package=False):
        part = part or self.part
        root = self.n.root
        (root / "tide.xum").write_text(design.source)
        selected = {k: v for k, v in self.pins.items() if k in design.ports}
        constraints = dict(self.board, pins=selected)
        if wrong_package:
            constraints["package"] = "different-package"
        (root / "pins.json").write_text(self.raw_board if constraints == self.board else json.dumps(constraints))
        source = ["xumi.toml", "--locked"] if locked else ["tide.xum"]
        report = self.call("implement", *source, "--device-data", device, "--pins", "pins.json",
                           "--seed", "1", "--out", label, reject=reject)
        if reject:
            return
        out = root / label
        image = (out / "image.bit").read_bytes()
        observation, failures = readback(part, design, image)
        if self.index == 1 and designated_fault(self.task.name, observation, failures):
            failures.append(self.task.fault)
        data = tomllib.loads((root / "named/device.toml").read_text())
        circuit = json.loads((out / "circuit.json").read_bytes())
        layout = json.loads((out / "layout.json").read_bytes())
        physical, issues = physical_report(part, design, data, report, circuit, layout, self.index == 0)
        if same is not None and image != same:
            issues.append("rollback.bytes")
        for issue in failures + issues:
            self.fail(issue, f"{label}：{issue}，镜像 {image.hex()}，首差 {str(observation.get('mismatches'))[:240]}")
        self.row["deliveries"].append(dict(label=label, source=design.source, **physical, **observation))
        return image

    def lock(self):
        root = self.n.root
        manifest = "version=1\ntop='tide'\nsource='tide.xum'\n[target]\n"
        for role in ("primitive", "toolchain", "device"):
            manifest += f"{role}='{role}.toml'\n"
            descriptor = f"schema=1\nkind='{role}'\nname='{role}'\nversion='1.0.0'\n"
            if role == "device":
                descriptor += (f"[config]\npart='{self.part.part}'\npackage='{self.part.package}'\n"
                               f"fabric_sha256='{self.row['package']['fabric_sha256']}'\n")
            (root / f"{role}.toml").write_text(descriptor)
        (root / "xumi.toml").write_text(manifest)
        p = self.n.run("project", "xumi.toml", "--write-lock")
        if p.returncode:
            raise Rejected(p.stderr)

    def change(self, design, data, image):
        """Apply a registered second edit to a copy, retaining the submitted source for restoration."""
        part, name = self.part, self.task.name
        path = self.n.root / "named/device.toml"
        original = path.read_text()
        modes, sites, switches = deepcopy(logic_records(data))
        if name == "D1":
            mode = modes.pop("haze")
            rename = dict(ore="new_sand", wet="new_frost", fog="new_silt")
            mode["inputs"] = [rename[p] for p in mode["inputs"]]
            mode["output"] = rename[mode["output"]]
            node = mode["nodes"][0]
            node["address"] = [rename[p] for p in node["address"]]
            for arc in mode["arcs"]:
                arc.update({"from": rename[arc["from"]], "to": rename[arc["to"]]})
            modes["squall"] = mode
            site = sites[0]
            site.update(name="tideline", mode="squall", pins={rename[p]: w for p, w in site["pins"].items()})
            switches.reverse()
        elif name == "D4":
            self.lock()
            self.deliver(design, "locked", locked=True, same=image)
            offsets = modes["wisp"]["nodes"][0]["offsets"]
            offsets[1], offsets[2] = offsets[2], offsets[1]
            part = replace(part, tables=(replace(part.tables[0], rows=(5, 6, 0, 2)),))
        elif name == "D5":
            for s in switches:
                if s["from"] == "metal_A1":
                    s["writes"] = [w for w in s["writes"] if w["bit"] != 7]
        elif name == "D6":
            sites.reverse()
        else:
            return
        path.write_text(fixed(part) + render(modes, sites, switches))
        if name == "D4":
            self.deliver(design, "stale", locked=True, reject="fabric_sha256")
            changed = self.deliver(design, "swapped", part=part)
            if changed == image:
                self.fail("same_name", "同名调换物理行后，非对称函数的镜像没有改变")
        elif name == "D5":
            self.deliver(design, "short", reject="unintended switch")
        else:
            self.deliver(design, "reordered", same=image)
        path.write_text(original)
        self.deliver(design, "unchanged", same=image, locked=name == "D4")

    def run(self, files):
        name, part, root = self.task.name, self.part, self.n.root
        if files.keys() != self.task.start.keys() or not files["device.toml"].startswith(fixed(part)):
            self.row["scope"] = False
            self.fail("scope", "改动越过允许区，请保留 # BEGIN EDIT 及其之前的全部原文。")
            return
        text = files["device.toml"]
        try:
            data = tomllib.loads(text)
            self.raw_board = files.get("pins.json", board(part, part.pins))
            self.board = json.loads(self.raw_board, object_pairs_hook=unique)
        except (ValueError, RecursionError) as e:
            self.row["syntax"] = False
            self.fail("syntax", str(e))
            return
        self.row["syntax"] = True
        prefix = tomllib.loads(fixed(part))
        if (not isinstance(self.board, dict) or set(self.board) != {"part", "package", "pins"}
                or self.board["part"] != part.part or self.board["package"] != part.package
                or data["sites"][:len(part.pins)] != prefix["sites"]
                or any("pad" in site for site in data["sites"][len(part.pins):])
                or any(key not in prefix and key != "switches" for key in data)):
            self.row["scope"] = False
            self.fail("scope", "不得更改器件身份、焊盘或非编辑字段。")
            return
        self.pins = self.board["pins"]
        if not isinstance(self.pins, dict) or not self.pins.keys() <= part.pins.keys():
            self.fail("board.pins", "pins 必须为板级端口到焊盘的映射。")
            return
        (root / "named").mkdir()
        path = root / "named/device.toml"
        path.write_text(text)
        self.row["package"] = self.call("device", "compile", "named", "--out", "packed")
        designs = [PUBLIC[name]] if not self.index else HIDDEN[name][self.index - 1]
        for i, design in enumerate(designs):
            image = self.deliver(design, f"direct{i}")
            self.deliver(design, f"received{i}", "packed", same=image)
            if name == "D6" or (name == "D3" and design == OLD):
                path.write_text(self.task.start["device.toml"])
                self.deliver(design, f"original{i}", same=image)
                path.write_text(text)
        self.row["compiled"] = True
        if name == "D6":
            modes, sites, _ = logic_records(data)
            if (len(modes) != 1 or len(sites) != 3 or len({s["mode"] for s in sites}) != 1
                    or any(m["role"] != "logic" or len(m["nodes"]) != 1 for m in modes.values())):
                self.fail("single.template", "要求一份逻辑定义、一个表节点、三处实例。")
        if self.index == 2:
            problem = complete_description(part, data, self.pins)
            if problem:
                self.fail(problem, f"器件声明与实际物理规则不符：{problem}")
            else:
                self.change(design, data, image)
            self.deliver(design, "wrong", reject="part/package mismatch", wrong_package=True)
            pack = root / "packed/device.pir.json"
            good = pack.read_bytes()
            pack.write_bytes(good[:len(good)//2])
            self.deliver(design, "truncated", "packed", reject="device.pir.json")
            pack.write_bytes(good)
            self.deliver(design, "restored", "packed", same=image)
        self.row["ok"] = not self.row["failures"]


def assess(exe, task, files, index):
    with Native(exe) as n:
        check = Assessment(n, task, index)
        try:
            check.run(files)
        except Rejected as error:
            check.fail("native", str(error)[:1200])
        return check.row
