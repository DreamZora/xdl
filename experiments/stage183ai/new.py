"""Three new designs: motion, qualified sampling and rate control."""
from random import Random

from .task import Task, rows


def snapshots(leaf, top, cell, top_body, cell_body, fault):
    """Keep the module boundaries, direct diagnostic taps and instance wiring fixed."""
    def replace(source, label, body):
        prefix, opening, rest = source.partition(f"// BEGIN {label}\n")
        _, closing, suffix = rest.partition(f"// END {label}")
        if not opening or not closing:
            raise ValueError(label)
        indent = prefix.split("\n")[-1]
        return prefix + opening + body + "\n" + indent + closing + suffix

    start = {"top.xum": top, leaf: cell}
    solution = {"top.xum": replace(top, "update", top_body),
                leaf: replace(cell, "decode", cell_body)}
    name, old, new = fault
    if solution[name].count(old) != 1:
        raise ValueError(f"{name}: non-unique mutation")
    mutant = {**solution, name: solution[name].replace(old, new)}
    return dict(start=start, solution=solution, mutant=mutant)


def shaft_vectors(case):
    # The order in this ring is mechanical travel, not binary magnitude.
    ring = (0, 1, 3, 2)
    paths = (
        [0, 1, 3, 2, 0, 2, 3, 1, 0, 2, 2, None, 0, 3, None, "home", 1, 0],
        [1, 2, 0, 1, 2, None, 3, 2, "reset", 2, 3, None, 0, 1, "home", 3, 2],
        [2, 1, 1, 3, 2, "home", *(list(ring) * 18), "reset", *reversed(ring)],
    )
    pins = [dict(rst=1, rebase=0, take=1, ab=3)]
    for item in paths[case]:
        pins.append(dict(rst=int(item == "reset"), rebase=int(item == "home"),
                         take=int(item is not None), ab=item if isinstance(item, int) else 2))

    def observe(state, pin):
        _, distance, fault = state
        return dict(phase_code=ring.index(pin["ab"]), position=distance % 64,
                    slip=int(fault))

    def advance(state, pin):
        if pin["rebase"]:
            return initial
        if not pin["take"]:
            return state
        old, distance, fault = state
        new = pin["ab"]
        if old is not None and old != new:
            here = ring.index(old)
            if new == ring[(here + 1) % 4]:
                distance += 1
            elif new == ring[here - 1]:
                distance -= 1
            else:
                fault = True
        return new, distance, fault

    initial = (None, 0, False)
    return rows(pins, initial, observe, advance)


def shaft():
    top = """module top(in clk: clock, in rst: bit, in rebase: bit, in take: bit, in ab: uint[2],
           out phase_code: uint[2], out position: uint[6], out slip: bit) {
    sync rising(clk) reset high(rst) {
        reg primed: bit = 0
        reg previous: uint[2] = 0
        reg ticks: uint[6] = 0
        reg bad: bit = 0
        inst disk = shaft_phase(ab = ab)
        // BEGIN update
        next primed = 0
        next previous = 0
        next ticks = 0
        next bad = 0
        // END update
        drive phase_code = disk.code
        drive position = ticks
        drive slip = bad
    }
}
"""
    cell = """module shaft_phase(in ab: uint[2], out code: uint[2]) {
    // BEGIN decode
    drive code = 0
    // END decode
}
"""
    update = """        let delta = disk.code -% previous
        let moved = take & primed
        next primed = rebase ? 0 : (primed | take)
        next previous = rebase ? 0 : (take ? disk.code : previous)
        next ticks = rebase ? 0 : (moved & (delta == 1)) ? ticks +% 1 :
                     (moved & (delta == 3)) ? ticks -% 1 : ticks
        next bad = rebase ? 0 : (bad | (moved & (delta == 2)))"""
    decode = """    let a = bit_at(ab, 1)
    drive code = cat(a, a ^ bit_at(ab, 0))"""
    fault = ("top.xum", "take ? disk.code", "(take & !(primed & (delta == 2))) ? disk.code")
    return Task(
        name="shaft", kind="new",
        prompt="""从骨架实现正交编码器。shaft_phase 把 ab 的正转环 00→01→11→10→00
组合译为 phase_code 0、1、2、3；即使停止采样或复位也实时显示。
top 每个 clk 上升沿处理一次：rst 同步高有效，其次 rebase；两者均清零位置和
粘滞的 slip，丢弃相位历史且不采样。其余仅 take 时接受 ab。第一次接受只建立
相位参考，之后每次与上一个接受值比较：正向一格 position 加一，反向一格减一，
六位回绕。相同则保持；跨两格保持位置并置 slip。所有接受值（含跨两格）都成为
下次的参考。两份文件分别实现组合译码和状态更新，保持 disk 实例、端口及现有
四个寄存器，全电路最多 10 位状态，不加拍。""",
        inputs=dict(rst=1, rebase=1, take=1, ab=2),
        outputs=dict(phase_code=2, position=6, slip=1),
        vectors=shaft_vectors, max_state=10, wiring={"top.disk.ab": ("input", 2, "ab")},
        **snapshots("shaft_phase.xum", top, cell, update, decode, fault),
    )


def sector_vectors(case):
    # Count alarm entries in a four-sample trailing window, not elapsed cycles.
    pins = [dict(rst=1, clear=0, valid=0, bearing=0, first=0, last=0)]
    if case == 0:
        for x in (3, 4, 0, 7, 8, 2, 9, 1, 7, 4):
            pins.append(dict(rst=0, clear=int(x == 9), valid=int(x != 2),
                             bearing=x, first=3, last=7))
        for x in (244, 0, 15, 1, 63, 124, 252, 4, 9):
            pins.append(dict(rst=0, clear=0, valid=1, bearing=x, first=240, last=10))
    else:
        rng = Random(410 + case)
        for i in range(160):
            first, last = (201, 13) if i < 8 else (rng.randrange(256), rng.randrange(256))
            if case == 2 and i % 5 == 0:
                last = first
            x = last if i < 4 else rng.choice([first, last, rng.randrange(256)])
            pins.append(dict(rst=int(i == 79), clear=int(i in (21, 121)),
                             valid=int(i < 4 or i % 7 != 0), bearing=x, first=first, last=last))
    # Exercise count rollover separately from pseudo-random samples.
    if case == 2:
        for x in (1, 1, 1, 0, 0, 0, 0) * 17:
            pins.append(dict(rst=0, clear=0, valid=1, bearing=x, first=1, last=1))

    def hit(pin):
        distance = (pin["bearing"] - pin["first"]) % 256
        return int(distance <= (pin["last"] - pin["first"]) % 256)

    def observe(state, pin):
        samples, entries = state
        return dict(in_arc=hit(pin), alarm=int(sum(samples) >= 3), entries=entries % 16)

    def advance(state, pin):
        if pin["clear"]:
            return initial
        if not pin["valid"]:
            return state
        samples, entries = state
        shifted = (*samples[-3:], hit(pin))
        return shifted, entries + int(sum(samples) < 3 <= sum(shifted))

    initial = ((0, 0, 0, 0), 0)
    return rows(pins, initial, observe, advance)


def sector():
    top = """module top(in clk: clock, in rst: bit, in clear: bit, in valid: bit,
           in bearing: uint[8], in first: uint[8], in last: uint[8],
           out in_arc: bit, out alarm: bit, out entries: uint[4]) {
    sync rising(clk) reset high(rst) {
        reg history: uint[4] = 0
        reg count: uint[4] = 0
        inst arc = sector_hit(bearing = bearing, first = first, last = last)
        // BEGIN update
        next history = 0
        next count = 0
        drive alarm = 0
        // END update
        drive in_arc = arc.hit
        drive entries = count
    }
}
"""
    cell = """module sector_hit(in bearing: uint[8], in first: uint[8], in last: uint[8],
                  out hit: bit) {
    // BEGIN decode
    drive hit = 0
    // END decode
}
"""
    update = """        let shifted = cat(slice(history, 2, 0), arc.hit)
        let a = bit_at(history, 0)
        let b = bit_at(history, 1)
        let c = bit_at(history, 2)
        let d = bit_at(history, 3)
        let three = (a & b & c) | (a & b & d) | (a & c & d) | (b & c & d)
        let enter = !three & arc.hit & ((a & b) | (a & c) | (b & c))
        next history = clear ? 0 : (valid ? shifted : history)
        next count = clear ? 0 : ((valid & enter) ? count +% 1 : count)
        drive alarm = three"""
    decode = """    let after_start = bearing >= first
    let before_end = bearing <= last
    drive hit = first <= last ? (after_start & before_end) : (after_start | before_end)"""
    fault = ("sector_hit.xum", "after_start | before_end", "after_start | (bearing < last)")
    return Task(
        name="sector", kind="new",
        prompt="""从骨架实现环形方位报警器。sector_hit 组合判断 bearing 是否在从 first 递增
到 last 的 8 位闭区间内。超过 255 回到 0；两端相等时只含一个方位。in_arc 实时
显示这个判断，不受时钟、复位或 valid 影响。top 在 clk 上升沿、valid 为 1 时
采入判断值而不是原始方位；无效拍不推进历史。alarm 表示最近四个有效样本中
至少三个命中，不足四个时较早空位视为未命中。entries 每逢 alarm 由 0 变 1
在同一沿加一，四位回绕。rst 同步高有效，clear 同样清空历史及计数，两者都优先
于采样。保留两份文件的接口、arc 接线与原有寄存器，最多 8 位状态，无额外延迟。""",
        inputs=dict(rst=1, clear=1, valid=1, bearing=8, first=8, last=8),
        outputs=dict(in_arc=1, alarm=1, entries=4),
        vectors=sector_vectors, max_state=8, wiring={"top.arc.bearing": ("input", 8, "bearing")},
        **snapshots("sector_hit.xum", top, cell, update, decode, fault),
    )


def quota_vectors(case):
    commands = (
        [(5, 0, 0, 0), (3, 8, 0, 1), (0, 8, 0, 1), (20, 9, 0, 1),
         (95, 100, 0, 1), (4, 0, 0, 1), (80, 2, 1, 1), (35, 36, 0, 1)],
        [(99, 0, 0, 0), (38, 100, 0, 1), (127, 101, 0, 1), (12, 99, 0, 1)],
        [(10, 2, 0, 1), (120, 0, 0, 1), (60, 0, 1, 0), (127, 100, 0, 1)],
    )
    pins = [dict(rst=1, close=0, refill=0, request=0, amount=0)]
    for supply, amount, close, request in commands[case]:
        pins.append(dict(rst=0, close=close, refill=supply, request=request, amount=amount))
    if case:
        rng = Random(755 + case)
        for i in range(75):
            pins.append(dict(rst=int(i == 31), close=int(i % 17 == 0),
                             refill=rng.randrange(128), request=rng.randrange(2),
                             amount=rng.choice([0, 1, 100, 101, 127, rng.randrange(128)])))

    def observe(state, pin):
        balance, paid = state
        return dict(quote=min(100, balance + pin["refill"]), balance=balance, paid=paid)

    def advance(state, pin):
        if pin["close"]:
            return initial
        funds = state[0] + pin["refill"]
        amount = pin["amount"]
        if pin["request"] and amount <= 100 and amount <= funds:
            return min(funds, 100) - amount, 1
        return min(funds, 100), 0

    initial = (0, 0)
    return rows(pins, initial, observe, advance)


def quota():
    top = """module top(in clk: clock, in rst: bit, in close: bit, in refill: uint[7],
           in request: bit, in amount: uint[7],
           out quote: uint[7], out balance: uint[7], out paid: bit) {
    sync rising(clk) reset high(rst) {
        reg funds: uint[7] = 0
        reg granted: bit = 0
        inst bucket = credit_cap(funds = funds, refill = refill)
        // BEGIN update
        next funds = 0
        next granted = 0
        // END update
        drive quote = bucket.total
        drive balance = funds
        drive paid = granted
    }
}
"""
    cell = """module credit_cap(in funds: uint[7], in refill: uint[7], out total: uint[7]) {
    // BEGIN decode
    drive total = 0
    // END decode
}
"""
    update = """        let permit = request & (amount <= bucket.total)
        next funds = close ? 0 : (permit ? bucket.total -% amount : bucket.total)
        next granted = !close & permit"""
    decode = """    let full = funds +& refill
    drive total = full > 100 ? 100 : slice(full, 6, 0)"""
    fault = ("credit_cap.xum", "funds +& refill", "funds +% refill")
    return Task(
        name="quota", kind="new",
        prompt="""从骨架实现额度控制。credit_cap 输出 quote = min(100, balance + refill)，
先求精确和再封顶。它是实时组合预览，始终使用当前 balance 和输入 refill，
包括复位期间以及更新后，绝非本拍旧预览的寄存值。
top 每个 clk 上升沿，rst（同步高有效）或 close 优先，清零 balance 和 paid。
否则先加补给并封顶，再用沿前 quote 判断：若 request 且 amount 不超过 quote，
则扣除 amount，并把 paid 置 1 一拍；否则不扣款，paid 为 0。连续获准可连续为 1；
零金额也允许。保留已有两份文件的端口、bucket 接线和寄存器，最多 8 位状态，不加拍。""",
        inputs=dict(rst=1, close=1, refill=7, request=1, amount=7),
        outputs=dict(quote=7, balance=7, paid=1),
        vectors=quota_vectors, max_state=8, wiring={"top.bucket.refill": ("input", 7, "refill")},
        **snapshots("credit_cap.xum", top, cell, update, decode, fault),
    )


def tasks():
    return [shaft(), sector(), quota()]
