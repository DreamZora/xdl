"""Reduce state without changing the leaf interface or any sampled output."""
from random import Random

from .task import Task, rows


def designs(start, revisions, fault):
    """Rebuild both source files without editing marker lines or interfaces."""
    solution = start.copy()
    for name, changes in revisions.items():
        for label, body in changes.items():
            text = solution[name]
            begin = f"        // BEGIN {label}\n"
            end = f"        // END {label}\n"
            first = text.index(begin) + len(begin)
            last = text.index(end, first)
            solution[name] = text[:first] + "        " + body + "\n" + text[last:]
    name, old, new = fault
    if solution[name].count(old) != 1:
        raise ValueError(f"ambiguous substitution {old}")
    mutant = {**solution, name: solution[name].replace(old, new)}
    return dict(start=start, solution=solution, mutant=mutant)


def scan_vectors(case):
    # Flatten the grid into a single circular tape. '+' and '-' are moves,
    # '.' is a stall, 'h' returns home even with reverse enabled.
    program = (
        "++++.++--.++++++.+++--h++++++++++++",
        "-.------.-.++++h-.+r-++-.----",
        "+" * 59 + "." + "-" * 69 + "h" + "++--" * 4,
    )[case]
    pins = [dict(rst=1, home=0, move=1, reverse=1)]
    for command in program:
        pins.append(dict(rst=int(command == "r"), home=int(command == "h"),
                         move=int(command != "."), reverse=int(command in "-hr.")))

    def observe(position, _):
        row, col = divmod(position, 8)
        return dict(row_mask=1 << row, col_mask=1 << col)

    def advance(position, pin):
        if pin["home"]:
            return 0
        delta = -1 if pin["reverse"] else 1
        return (position + pin["move"] * delta) % 56

    return rows(pins, 0, observe, advance)


def grid_scan():
    start = {
        "top.xum": """module top(
    in clk: clock, in rst: bit, in home: bit, in move: bit, in reverse: bit,
    out row_mask: uint[7], out col_mask: uint[8]
) {
    sync rising(clk) reset high(rst) {
        // BEGIN row_storage
        reg ring: uint[7] = 1
        // END row_storage
        inst scan = columns(clk = clk, rst = rst, home = home, move = move, reverse = reverse)
        // BEGIN row_update
        let forward = cat(slice(ring, 5, 0), bit_at(ring, 6))
        let backward = cat(bit_at(ring, 0), slice(ring, 6, 1))
        next ring = home ? 1 : scan.wrap ? (reverse ? backward : forward) : ring
        drive row_mask = ring
        // END row_update
        drive col_mask = scan.mask
    }
}
""",
        "columns.xum": """module columns(
    in clk: clock, in rst: bit, in home: bit, in move: bit, in reverse: bit,
    out mask: uint[8], out wrap: bit
) {
    sync rising(clk) reset high(rst) {
        // BEGIN column_update
        reg rotor: uint[8] = 1
        let forward = cat(slice(rotor, 6, 0), bit_at(rotor, 7))
        let backward = cat(bit_at(rotor, 0), slice(rotor, 7, 1))
        next rotor = home ? 1 : move ? (reverse ? backward : forward) : rotor
        drive mask = rotor
        drive wrap = !home & move & (reverse ? bit_at(rotor, 0) : bit_at(rotor, 7))
        // END column_update
    }
}
""",
    }
    return Task(
        name="grid_scan", kind="refactor",
        prompt="""重构 7 行 8 列点阵扫描器，去掉独热寄存器。保留 top、columns 及实例 scan 的接口和接线。
行列输出仍为独热，最低位对应序号 0。同步高复位 rst 最优先，home 次之，两者都回到行 0 列 0。
否则 move=0 保持，move=1 沿行优先顺序移动一格；reverse=0 前进，1 后退。
列 7 前进到下一行列 0，列 0 后退到上一行列 7；首尾两行循环相接。
子模块的 wrap 仅在 !home、move 和当前列即将沿指定方向跨行同时成立时为 1，与 rst 无关。
两个模块分别保存行和列，沿前仍看到旧坐标，沿后立即输出新坐标。只能用寄存器存状态。""",
        inputs=dict(rst=1, home=1, move=1, reverse=1),
        outputs=dict(row_mask=7, col_mask=8), vectors=scan_vectors, max_state=6,
        wiring={"top.scan.reverse": ("input", 1, "reverse")},
        **designs(
            start,
            {
                "top.xum": {
                    "row_storage": "reg index: uint[3] = 0",
                    "row_update": """let unit: uint[7] = 1
        let forward: uint[3] = index == 6 ? 0 : index +% 1
        let backward: uint[3] = index == 0 ? 6 : index -% 1
        next index = home ? 0 : scan.wrap ? (reverse ? backward : forward) : index
        drive row_mask = shl(unit, index)""",
                },
                "columns.xum": {
                    "column_update": """reg col: uint[3] = 0
        let unit: uint[8] = 1
        next col = home ? 0 : move ? (reverse ? col -% 1 : col +% 1) : col
        drive mask = shl(unit, col)
        drive wrap = !home & move & (reverse ? (col == 0) : (col == 7))""",
                },
            },
            ("top.xum", "index == 0 ? 6 : index -% 1", "index -% 1"),
        ),
    )


def token_vectors(case):
    # Observe the suffix of the actual input log rather than a transition table.
    stream = (
        [2, 5, None, 2, None, 4, 5, 5, 7, None, 5, 5, 5, 7, 2, 2, 5, 2, 7],
        [2, 5, 2, 5, 2, None, 5, 2, "clear", 5, 5, "rst", 7, 5, 5, None, 7],
        [5, 2, 5, 2, None, 5, None, 2, "clear", 2, 5, "clear", 2, 5, 5, 7],
    )[case]
    if case == 2:
        rng = Random(722)
        stream.extend(rng.choice([2, 2, 5, 5, 7, 0, 3, None, "clear", "rst"]) for _ in range(121))
    pins = [dict(rst=1, clear=0, take=1, code=5)]
    for item in stream:
        pins.append(dict(rst=int(item == "rst"), clear=int(item == "clear"),
                         take=int(item is not None), code=item if isinstance(item, int) else 2))

    def observe(log, _):
        return dict(opener=int(log[-3:] == [2, 5, 2]), closer=int(log[-3:] == [5, 5, 7]))

    def advance(log, pin):
        if pin["clear"]:
            return []
        return log + [pin["code"]] if pin["take"] else log

    return rows(pins, [], observe, advance)


def delimiters():
    start = {
        "top.xum": """module top(
    in clk: clock, in rst: bit, in clear: bit, in take: bit, in code: uint[3],
    out opener: bit, out closer: bit
) {
    sync rising(clk) reset high(rst) {
        // BEGIN close_storage
        reg buffer_q: uint[9] = 0
        // END close_storage
        inst prefix = open_marker(clk = clk, rst = rst, clear = clear, take = take, code = code)
        // BEGIN close_detect
        next buffer_q = clear ? 0 : take ? cat(slice(buffer_q, 5, 0), code) : buffer_q
        drive closer = buffer_q == 367
        // END close_detect
        drive opener = prefix.found
    }
}
""",
        "open_marker.xum": """module open_marker(
    in clk: clock, in rst: bit, in clear: bit, in take: bit, in code: uint[3],
    out found: bit
) {
    sync rising(clk) reset high(rst) {
        // BEGIN open_detect
        reg history: uint[9] = 0
        next history = clear ? 0 : take ? cat(slice(history, 5, 0), code) : history
        drive found = history == 170
        // END open_detect
    }
}
""",
    }
    return Task(
        name="delimiters", kind="refactor",
        prompt="""串行分隔符检测器的两条移位链占用过大。只保存判断后续符号所需的匹配进度。
保留模块 top、open_marker 和实例 prefix 的接口及接线。父模块检测结束符，子模块检测起始符。
每上升沿同步高复位 rst 或 clear 优先，清空两条历史；其余沿只在 take=1 时接收三位无符号 code。
opener（即 found）表示最近三个已收符号依次为 2,5,2，closer 表示依次为 5,5,7。
不足三个时均为零。允许重叠匹配，停顿不能清除进度或已命中的输出。沿前看原结果，沿后立即更新。
不能增设存储器、改变层次或借测试长度简化。""",
        inputs=dict(rst=1, clear=1, take=1, code=3),
        outputs=dict(opener=1, closer=1), vectors=token_vectors, max_state=4,
        wiring={"top.prefix.code": ("input", 3, "code")},
        **designs(
            start,
            {
                "top.xum": {
                    "close_storage": "reg count: uint[2] = 0",
                    "close_detect": """let prior_five = (count == 1) | (count == 2)
        let match_len: uint[2] = code == 5 ? (prior_five ? 2 : 1) :
                                 ((count == 2) & (code == 7)) ? 3 : 0
        next count = clear ? 0 : take ? match_len : count
        drive closer = count == 3""",
                },
                "open_marker.xum": {
                    "open_detect": """reg count: uint[2] = 0
        let prior_two = (count == 1) | (count == 3)
        let match_len: uint[2] = code == 2 ? (count == 2 ? 3 : 1) :
                                 (prior_two & (code == 5)) ? 2 : 0
        next count = clear ? 0 : take ? match_len : count
        drive found = count == 3""",
                },
            },
            ("open_marker.xum", "(count == 1) | (count == 3)", "count == 1"),
        ),
    )


def envelope_vectors(case):
    # The min/max and quantization here apply to the full capture window.
    samples = (
        [0xE37, 0xEFF, 0xDA1, None, 0x041, 0xFFF, "flush", 0xAAA, 0xAA0, None, 0xBBC],
        [0x881, 0x246, "restart", None, 0xFFE, 1, "reset", 0x104, 0x100, 0x0FF],
        [0, 4095, None, "restart", 0x738, 0x781, 0x7EF, "flush", None, 0xDE0, 0x002],
    )[case]
    if case == 2:
        samples.extend((j * 1373) % 4096 for j in range(65))
    pins = [dict(rst=1, flush=0, take=1, sample=4095)]
    for item in samples:
        pins.append(dict(rst=int(item == "reset"), flush=int(item in ("flush", "restart")),
                         take=int(item not in (None, "restart")),
                         sample=item if isinstance(item, int) else 0x573))

    def observe(window, _):
        upper = max(window, default=0) // 256
        lower = min(window, default=4095) // 256
        return dict(ceiling=upper, floor_q=lower, spread=max(0, upper - lower))

    def advance(window, pin):
        if pin["flush"]:
            return []
        return window + [pin["sample"]] if pin["take"] else window

    return rows(pins, [], observe, advance)


def envelope():
    start = {
        "top.xum": """module top(
    in clk: clock, in rst: bit, in flush: bit, in take: bit, in sample: uint[12],
    out ceiling: uint[4], out floor_q: uint[4], out spread: uint[4]
) {
    sync rising(clk) reset high(rst) {
        // BEGIN upper_storage
        reg best: uint[12] = 0
        // END upper_storage
        inst valley = minimum(clk = clk, rst = rst, flush = flush, take = take, sample = sample)
        // BEGIN upper_update
        let bucket = slice(best, 11, 8)
        next best = flush ? 0 : (take & (sample > best)) ? sample : best
        // END upper_update
        drive ceiling = bucket
        drive floor_q = valley.level
        drive spread = bucket < valley.level ? 0 : bucket -% valley.level
    }
}
""",
        "minimum.xum": """module minimum(
    in clk: clock, in rst: bit, in flush: bit, in take: bit, in sample: uint[12],
    out level: uint[4]
) {
    sync rising(clk) reset high(rst) {
        // BEGIN lower_update
        reg smallest: uint[12] = 4095
        next smallest = flush ? 4095 : (take & (sample < smallest)) ? sample : smallest
        drive level = slice(smallest, 11, 8)
        // END lower_update
    }
}
""",
    }
    return Task(
        name="envelope", kind="refactor",
        prompt="""测量窗口只公布 16 档的振幅包络，不需要保留两份完整 ADC 极值。
保留 top、minimum 和 valley 的接口、接线和层次；父模块求上界，子模块求下界，仅用寄存器。
同步高复位 rst 或 flush 清空窗口，即使 take=0 也必须清空；同沿 take=1 的样本也应丢弃。
其余上升沿仅在 take=1 时采入 sample。ceiling 和 floor_q 分别是本窗口最大和最小无符号样本
各自向下整除 256 后的四位档号，子模块 level 即 floor_q。spread 是两档号之差。
空窗口输出依次为 0、15、0。检查沿前旧值和沿后新值。保留固定 drive 使用的局部名 bucket。""",
        inputs=dict(rst=1, flush=1, take=1, sample=12),
        outputs=dict(ceiling=4, floor_q=4, spread=4), vectors=envelope_vectors, max_state=8,
        wiring={"top.valley.sample": ("input", 12, "sample")},
        **designs(
            start,
            {
                "top.xum": {
                    "upper_storage": "reg best: uint[4] = 0",
                    "upper_update": """let current = slice(sample, 11, 8)
        next best = flush ? 0 : (take & (current > best)) ? current : best
        let bucket = best""",
                },
                "minimum.xum": {
                    "lower_update": """reg smallest: uint[4] = 15
        let current = slice(sample, 11, 8)
        next smallest = flush ? 15 : (take & (current < smallest)) ? current : smallest
        drive level = smallest""",
                },
            },
            ("minimum.xum", "flush ? 15", "(flush & take) ? 15"),
        ),
    )


def tasks():
    return [grid_scan(), delimiters(), envelope()]
