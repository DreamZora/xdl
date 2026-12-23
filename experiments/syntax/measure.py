"""Compare example size and in-process compilation time at default parameters."""

from pathlib import Path
from random import Random
from statistics import median
from time import perf_counter_ns

from .frontend import compile_source, tokenize


EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
VARIANTS = ("next", "clocked", "step")
ROUNDS = 21
SEED = 42


def main():
    circuits = sorted({p.parent.name for v in VARIANTS for p in EXAMPLES.glob(f"*/{v}.xdl")})
    if not circuits:
        raise SystemExit(f"No examples under {EXAMPLES}")
    sources, sizes = {}, {}
    for circuit in circuits:
        for variant in VARIANTS:
            path = EXAMPLES / circuit / f"{variant}.xdl"
            text = path.read_text(encoding="utf-8")
            design = compile_source(text)
            if design.variant != variant:
                raise SystemExit(f"{path}: expected {variant}, got {design.variant}")
            design.rtl()  # One untimed warm-up for each source.
            lines = sum(len(tokenize(line)) > 1 for line in text.splitlines())
            sources[circuit, variant] = text
            sizes[circuit, variant] = lines, len(tokenize(text)) - 1

    rng = Random(SEED)
    order = list(sources)
    samples = {key: [] for key in order}
    totals = {v: [] for v in VARIANTS}
    for _ in range(ROUNDS):
        rng.shuffle(order)
        elapsed = dict.fromkeys(VARIANTS, 0)
        for key in order:
            text = sources[key]
            start = perf_counter_ns()
            compile_source(text).rtl()
            duration = perf_counter_ns() - start
            samples[key].append(duration)
            elapsed[key[1]] += duration
        for variant in VARIANTS:
            totals[variant].append(elapsed[variant])

    print(f"每格为有效行 / XDL 词法单元 / 编译中位数（µs）。"
          f"默认参数，每份预热 1 次，交错测量 {ROUNDS} 轮，种子 {SEED}。")
    print("计时含解析、展开和 RTL 生成，排除进程启动、文件读写、仿真与综合。"
          "合计耗时取每轮全部电路用时之和的中位数。\n")
    print("| 电路 | " + " | ".join(VARIANTS) + " |")
    print("| --- |" + " ---: |" * len(VARIANTS))
    for circuit in [*circuits, None]:
        row = [circuit or "合计"]
        for v in VARIANTS:
            if circuit is None:
                lines, tokens = map(sum, zip(*(sizes[c, v] for c in circuits)))
                times = totals[v]
            else:
                lines, tokens = sizes[circuit, v]
                times = samples[circuit, v]
            row.append(f"{lines} / {tokens} / {median(times) / 1000:.1f}")
        print("| " + " | ".join(row) + " |")


if __name__ == "__main__":
    main()
