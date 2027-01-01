"""Frozen P1–P6 project edits. The public packet only reads the original projects."""
from dataclasses import dataclass
import json
import tomllib

from .native import Native
from . import profile_fabric as fabric
from .profile_reader import PROFILES, require
from .profile_runs import Runs, implement

BASE = 'version = 1\ntop = "pair"\nsource = "pair.xum"\n'
ROOT = "project"


def section(name):
    return f'[[config]]\nname = "{name}"\n'


def render(names, settings):
    def setting(name):
        if name not in settings:
            return ""
        return f'implementation = {{ opt = "{settings[name]}" }}\n'
    return BASE + setting(ROOT) + "".join(section(k) + setting(k) for k in names)


@dataclass(frozen=True)
class Project:
    configs: tuple
    initial: dict
    target: dict
    wrong: dict
    edits: tuple


@dataclass(frozen=True)
class Task:
    name: str
    expr: str
    truth: int
    shared: int
    dual: int
    prompt: str
    projects: dict
    public: tuple
    hidden: tuple
    probe: str
    override: str
    fault: str

    def manifests(self, layer):
        return {f"{name}/xumi.toml": render(p.configs, getattr(p, layer))
                for name, p in self.projects.items()}

    @property
    def start(self):
        return self.manifests("initial")

    @property
    def solution(self):
        return self.manifests("target")

    @property
    def mutant(self):
        return self.manifests("wrong")


def tasks():
    batches = ("alpha", "beta")
    seasons = ("field", "lab")
    lab = dict(project="balanced-3")
    colors = ("red", "amber", "white", "blue")
    stations = ("inlet", "outlet", "spur")
    return {
        "P1": Task("P1", "a & !b", 0x2, 850, 550,
                   "新建 · 双批供货。只为 dawn 新建工程公共 area-1（D），为 dusk 新建工程公共 "
                   "area-2（S）。两个工程的 alpha 和 beta 均继承各自的公共值，不加局部值。",
                   {"dawn": Project(batches, {}, dict(project="area-1"), dict(project="area-1"), (ROOT,)),
                    "dusk": Project(batches, {}, dict(project="area-2"), dict(project="area-1"), (ROOT,))},
                   ("dawn.alpha",), ("dusk.alpha", "dawn.beta", "dusk.beta"),
                   "dawn.beta", "area-2", "dusk.alpha.occupied"),
        "P2": Task("P2", "!a & b", 0x4, 900, 350,
                   "扩展 · 峰期留位。只为 saffron 的 rush 和 reserve 分别增加局部 area-2（D）"
                   "和 area-3（S）。公共 area-1 和 normal 原样保留，normal 继续继承（D）。",
                   {"saffron": Project(("normal", "rush", "reserve"), dict(project="area-1"),
                                       dict(project="area-1", rush="area-2", reserve="area-3"),
                                       dict(project="area-1", rush="area-2", reserve="area-2"),
                                       ("rush", "reserve"))},
                   ("saffron.rush",), ("saffron.reserve", "saffron.normal"),
                   "saffron.reserve", "area-2", "saffron.reserve.occupied"),
        "P3": Task("P3", "a ^ b", 0x6, 800, 740,
                   "扩展 · 两季遥测。只增加 field 的局部档位：reed 选 balanced-1（S），"
                   "moss 选 balanced-2（D）。两边的公共 balanced-3 和 lab 都不改，lab 继续继承（D）。",
                   {"reed": Project(seasons, lab, dict(lab, field="balanced-1"),
                                    dict(lab, field="balanced-2"), ("field",)),
                    "moss": Project(seasons, lab, dict(lab, field="balanced-2"),
                                    dict(lab, field="balanced-2"), ("field",))},
                   ("moss.field",), ("reed.field", "reed.lab", "moss.lab"),
                   "reed.field", "balanced-2", "reed.field.occupied"),
        "P4": Task("P4", "a | b", 0xe, 300, 260,
                   "修复 · 边岸调度。只修 estuary 的两处误设：公共档位改为 balanced-2（S），"
                   "relay 局部改为 balanced-3（D）。beacon 和 ferry 仍须继承公共值，"
                   "档位必须与原锁一致，即使两个档位产生相同字节。",
                   {"estuary": Project(("relay", "beacon", "ferry"),
                                       dict(project="balanced-1", relay="balanced-2"),
                                       dict(project="balanced-2", relay="balanced-3"),
                                       dict(project="balanced-1", relay="balanced-3"),
                                       (ROOT, "relay"))},
                   ("estuary.relay",), ("estuary.beacon", "estuary.ferry"),
                   "estuary.relay", "balanced-2", "estuary.beacon.profile"),
        "P5": Task("P5", "!(a & b)", 0x7, 670, 640,
                   "等价重构 · 港区信号。将 jet 的逐配置偏好收敛为一项工程公共值和仅一个局部例外。"
                   "red、amber、white 均须继承 timing-1（S），blue 保留 timing-2（D），"
                   "原有四项配置的生效档位和实际交付都不能改变。",
                   {"jet": Project(colors, dict(red="timing-1", amber="timing-1", white="timing-1",
                                                blue="timing-2"),
                                   dict(project="timing-1", blue="timing-2"),
                                   dict(project="timing-1", white="timing-2"), (ROOT, *colors))},
                   ("jet.red",), ("jet.amber", "jet.white", "jet.blue"),
                   "jet.blue", "timing-1", "jet.white.occupied"),
        "P6": Task("P6", "a & b", 0x8, 430, 420,
                   "等价重构 · 跨站信号。coral、pearl 各设一项独立的工程公共值，只有 spur 留局部例外。"
                   "coral 的 inlet、outlet 继承 timing-2（S），spur 为 timing-3（D）；"
                   "pearl 的 inlet、outlet 继承 timing-3（D），spur 为 timing-2（S）。"
                   "六项配置的生效档位和实际交付都不变，不共享清单或引入新依赖。",
                   {"coral": Project(stations, dict(inlet="timing-2", outlet="timing-2", spur="timing-3"),
                                     dict(project="timing-2", spur="timing-3"),
                                     dict(project="timing-2", spur="timing-3"), (ROOT, *stations)),
                    "pearl": Project(stations, dict(inlet="timing-3", outlet="timing-3", spur="timing-2"),
                                     dict(project="timing-3", spur="timing-2"),
                                     dict(project="timing-3", spur="timing-3"), (ROOT, *stations))},
                   ("coral.inlet", "pearl.inlet"), ("coral.outlet", "pearl.outlet", "coral.spur", "pearl.spur"),
                   "pearl.spur", "timing-3", "pearl.spur.occupied"),
    }


def material(exe, task):
    original = task.start
    extra = fabric.inputs(task, original)
    context = []
    with Native(exe) as n:
        fabric.put(n.root, {**original, **extra})
        for i, name in enumerate(task.public):
            out = f"original{i}"
            result = implement(n, name, out, device="part")
            result.check_returncode()
            result = n.run("device", "inspect", "--report", f"{out}/report.json")
            result.check_returncode()
            summary = json.loads(result.stdout)
            info = {key: summary[key] for key in ("config", "resources", "switches", "scenarios")}
            if summary["selection"] is None:
                result = n.run("device", "inspect", "part", "--site", "seat0", "--switch", "l0",
                               "--switch", "l1", "--switch", "r0", "--switch", "r2")
                result.check_returncode()
                info.update(selection=None, matches=json.loads(result.stdout)["matches"])
            else:
                info["selection"] = {key: summary["selection"][key] for key in (
                    "profile", "source", "revision", "criteria", "decided_by",
                    "winner", "runner_up", "winner_minus_runner_up")}
            context.append(f"{name}：" + json.dumps(info, ensure_ascii=False))
    prompt = (f"{task.prompt}\n只改 {'、'.join(original)} 中上述 implementation.opt 及其归属层级。"
              "公共偏好写在 source 行之后、第一个 [[config]] 之前，局部偏好写在对应 name 行之后。"
              "保留其余字节、顺序和全部配置。不得修改设计、时序、器件、板、种子、预算、原锁、命令或工具。"
              "有锁时须与原锁一致；临时命令行覆盖撤回后须恢复本稿选择。\n"
              f"输入 a、b 各取 0 或 1；独立输出 l、r 同时为 {task.expr}，组合、零状态、零附加拍。"
              f"同一 1000 ps 上限下，S 共用一席（{task.shared} ps），D 左右各用一席（{task.dual} ps）。"
              f"公开检查：{'、'.join(task.public)}。")
    inputs = (f"每个工程用本目录的 pair.xum，板级 pins.json，器件 {fabric.part(task)}，封装 {fabric.PACKAGE}。"
              "种子 1，原生默认搜索。十个等价位置中只允许第 0 席到 l 和 r、第 1 席到 l、第 2 席到 r，"
              "其他七席接别的封装脚。混用公共席和单边席仍有慢路径。"
              f"输入连接 40 ps，表弧 120 ps，公共与单侧输出连接分别 {task.shared - 160}、{task.dual - 160} ps，"
              "连接均含 10 ps 焊盘。clk 仅作上升沿 I/O 参考。"
              "镜像按席位顺序共十字节，每字节低四位按 a+2b 查表，位 4、5 控制左、右出口，"
              "位 6、7 使能 a、b，未用席位全零。"
              "合法档位为 " + "、".join(PROFILES)
              + "。工程清单写法可查 project.md；选档和实际交付分别见 profile.md、implement.md。")
    return dict(prompt=prompt, inputs=inputs, context="原稿的 device inspect 摘录：\n" + "\n".join(context),
                extra=extra, tools=n.tools)


def blocks(text, project):
    """Every unchanged byte belongs to an anchor or an immutable preference block."""
    if not text.startswith(BASE):
        return None
    rest = text[len(BASE):]
    result = {}
    previous = ROOT
    for name in project.configs:
        result[previous], sep, rest = rest.partition(section(name))
        if not sep:
            return None
        previous = name
    result[previous] = rest
    return result


def settings(task, files):
    if files.keys() != task.start.keys():
        return False, None, "工程文件集合已变更", {}
    error = ""
    scope = True
    syntax = True
    choices = {}
    for name, project in task.projects.items():
        path = f"{name}/xumi.toml"
        actual = blocks(files[path], project)
        before = blocks(task.start[path], project)
        if actual is None or any(actual[k] != v for k, v in before.items() if k not in project.edits):
            scope = False
            error = error or f"{path}：请保留非编辑区原字节。"
        try:
            doc = tomllib.loads(files[path])
        except (ValueError, RecursionError) as exc:
            syntax = False
            error = error or f"{path}：{exc}"
            continue
        root = doc.pop("implementation", None)
        entries = doc.pop("config", None)
        if (doc != tomllib.loads(BASE) or not isinstance(entries, list)
                or not all(isinstance(entry, dict) for entry in entries)):
            scope = False
            error = error or f"{path}：只允许修改实现偏好。"
            continue
        values = [root, *(entry.pop("implementation", None) for entry in entries)]
        if entries != [{"name": k} for k in project.configs]:
            scope = False
            error = error or f"{path}：请保留原配置和顺序。"
            continue
        if any(isinstance(v, dict) and v.keys() - {"opt"} for v in values):
            scope = False
            error = error or f"{path}：implementation 中只可改 opt。"
        choices[name] = {k: v.get("opt") for k, v in zip((ROOT, *project.configs), values, strict=True)
                         if isinstance(v, dict)}
    return scope, syntax, error, choices


def assess(exe, task, files, index):
    scope, syntax, error, choices = settings(task, files)
    if error:
        failures = [key for key, value in (("scope", scope), ("syntax", syntax)) if value is False]
        return dict(scope=scope, syntax=syntax, compiled=False, ok=False, error=error,
                    failures=failures, tools=[])
    require(index in (0, 1, 2), "unknown group", index)
    with Native(exe) as n:
        return Runs(n, task, files, choices).check(index)
