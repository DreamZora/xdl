"""Render the per-operation appendix from audited samples. No timing is performed here."""
from .report import BLOCKS, complete
from ..f62verify import SEVEN
from ..stage87mixed import CASES
from ..stage87mixed.__main__ import CPUS, KEYS

DESIGNS = dict(pipe="流水隐式沿", alu="组合算术", event="流水显式事件",
               held="流水保持与停钟", mixed="129 位配对")
PHASES = dict(source="首次提交源码", cold="首次两行", long="首次长重放", reuse="复用两行",
              error="第 1,025 行首差", repair="修复后两行", again="再次长重放")


def label(k):
    core, circuit, key = k.split(".")
    return f"{core} | {DESIGNS[circuit]}，{PHASES[key]}"


def base(v):
    return max(v["base"], v["repeat"])


def pair(v):
    return f'{base(v)/1000:.3f} → {v["fast"]/1000:.3f} ({v["pct"]:+.2f}%)'


def table(report):
    old = report["combined"]
    new = report["final"]
    yield "## 原七项与管道修复前的三项"
    yield ""
    yield "表内单位为微秒。每一列分别使用该次实验的两个基线 P95 的较大值，箭头右侧为对应实测程序。粗体表示增加超过 5%。第一列为原 102 次，后两列为独立文件各 306 次的第 291 项。"
    yield ""
    yield "| CPU | 操作 | 1.0.0 | 修复前 | 1.0.1 |"
    yield "| ---: | --- | ---: | ---: | ---: |"
    for k in dict.fromkeys([*SEVEN, *old["tail"], *new["tail"]]):
        values = [report["pre_flush_comparison"]["seven"].get(k, {}).get("1.0.0"),
                  old["points"][k]["wall_p95_ns"], new["points"][k]["wall_p95_ns"]]
        cells = ["见旧归档" if v is None else
                 f"**{pair(v)}**" if v["fast"]*100 > base(v)*105 else pair(v) for v in values]
        yield f"| {label(k)} | " + " | ".join(cells) + " |"
    yield ""
    yield "## 每次独立测量中超过 5% 的位置"
    yield ""
    yield "同一位置可出现多次。下表保留单次风险，累计样本不能抵消它们。三组编号依执行顺序，负对照的三个位置都使用完全相同的开发版程序。"
    yield ""
    yield "| 版本 | 组 | CPU | 操作 | 基线 → 实测 P95（微秒） | 多等（微秒） |"
    yield "| --- | ---: | ---: | --- | ---: | ---: |"
    for name, runs in [("修复前", report["independent"]), ("同程序", {"release": report["identical"]}),
                       ("1.0.1", report["fixed"])]:
        for i, block in enumerate(BLOCKS, 1):
            if block not in runs:
                continue
            risks = runs[block]["tail"]
            if not risks:
                yield f"| {name} | {i} | — | 全部在限内 | — | — |"
            for key, v in sorted(risks.items()):
                yield f'| {name} | {i} | {label(key)} | {pair(v)} | {v["delta"]/1000:+.3f} |'
    yield ""
    yield "## 1.0.1 全部 70 个位置"
    yield ""
    yield "每位置 306 次。依次为墙钟 P95 的开发版与发行版（微秒）、子进程 CPU 的 P95 变化、开发版与发行版的累计最高内存（KiB）、三组中各自超过墙钟风险线的次数。短请求的 CPU 时间和墙钟独立采样。"
    yield ""
    yield "| CPU | 操作 | 墙钟 P95 | CPU 变化 | 内存 | 越线次数 |"
    yield "| ---: | --- | ---: | ---: | ---: | ---: |"
    for case in CASES:
        for key in KEYS:
            for cpu in CPUS:
                name = f"{cpu}.{case}.{key}"
                r = new["points"][name]
                wall, peak = pair(r["wall_p95_ns"]), r["peak_kib"]
                if r["p95_risk"]:
                    wall = "**" + wall + "**"
                yield (f'| {label(name)} | {wall} | {r["cpu_p95_ns"]["pct"]:+.2f}% | '
                       f'{base(peak):,} → {peak["fast"]:,} | {new["counts"].get(name, 0)} |')


if __name__ == "__main__":
    print("\n".join(table(complete())))
