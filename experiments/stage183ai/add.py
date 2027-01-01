"""New extension tasks. Every new mode crosses an existing top/leaf boundary."""
from .task import Task, rows


def optical_vectors(case):
    # take, calibrate, raw_a, raw_b, dark_a, dark_b
    samples = [
        (1, 0, 471, 10, 200, 68),
        (1, 1, 110, 73, 73, 73),
        (0, 1, 37, 211, 88, 88),
        (1, 1, 4, 511, 6, 6),
        (1, 1, 311, 0, 22, 22),
        (0, 0, 0, 0, 0, 0),
        (1, 0, 7, 72, 12, 300),
    ]
    if case == 1:
        samples.extend([
            (1, 1, 0, 511, 0, 511),
            (1, 1, 511, 511, 511, 0),
            (1, 1, 240, 240, 241, 239),
            (0, 0, 27, 35, 16, 32),
        ])
    if case == 2:
        samples.extend((i % 3 != 1, i % 5 != 4, 17 * i % 512, (i + 380) % 512,
                        (i * 3 + 18) % 512, 511 - i) for i in range(47))
    stimuli = [dict(rst=1, take=0, calibrate=0, raw_a=0, raw_b=0, dark_a=0, dark_b=0)]
    for i, (take, mode, a, b, da, db) in enumerate(samples):
        stimuli.append(dict(rst=int(i == 22), take=int(take), calibrate=int(mode),
                            raw_a=a, raw_b=b, dark_a=da, dark_b=db))

    def advance(old, pins):
        if not pins["take"]:
            return old
        corrected = {}
        for lane in ("a", "b"):
            reading = pins["raw_" + lane]
            if pins["calibrate"]:
                reading -= pins["dark_" + lane]
            corrected["value_" + lane] = max(0, reading)
            corrected["clip_" + lane] = int(reading < 0)
        return corrected

    return rows(stimuli, dict(value_a=0, clip_a=0, value_b=0, clip_b=0),
                lambda result, pins: result, advance)


def optical():
    top = """module top(
    in clk: clock, in rst: bit, in take: bit, in calibrate: bit,
    in raw_a: uint[9], in raw_b: uint[9], in dark_a: uint[9], in dark_b: uint[9],
    out value_a: uint[9], out value_b: uint[9], out clip_a: bit, out clip_b: bit
) {
    sync rising(clk) reset high(rst) {
        // BEGIN sensors
        inst left = pedestal(clk = clk, rst = rst, take = take,
                             reading = raw_a, offset = 0, active = 0)
        inst right = pedestal(clk = clk, rst = rst, take = take,
                              reading = raw_b, offset = 0, active = 0)
        // END sensors
        drive value_a = left.q
        drive value_b = right.q
        drive clip_a = left.clipped
        drive clip_b = right.clipped
    }
}
"""
    leaf = """module pedestal(
    in clk: clock, in rst: bit, in take: bit,
    in reading: uint[9], in offset: uint[9], in active: bit,
    out q: uint[9], out clipped: bit
) {
    sync rising(clk) reset high(rst) {
        reg held: uint[9] = 0
        reg flag: bit = 0
        // BEGIN compensate
        next held = take ? reading : held
        next flag = 0
        // END compensate
        drive q = held
        drive clipped = flag
    }
}
"""

    def connect(a, b):
        return top.replace("reading = raw_a, offset = 0", f"reading = raw_a, offset = {a}").replace(
            "reading = raw_b, offset = 0", f"reading = raw_b, offset = {b}").replace(
            "active = 0", "active = calibrate")

    calibrated = leaf.replace("""        next held = take ? reading : held
        next flag = 0""", """        let underflow = active & (reading < offset)
        let data = active ? (reading -% offset) : reading
        next held = take ? (underflow ? 0 : data) : held
        next flag = take ? underflow : flag""")
    return Task(
        name="optical_pedestal", kind="add",
        prompt="""为双光路采样增加逐路暗电平扣除。保留两个 pedestal 实例、端口和时钟，左路对应 a，右路对应 b。
顶层只调整实例接线：reading 直接接本路 raw，offset 接本路 dark，active 接 calibrate，take 两路共用。
处理在 pedestal 内完成。同步高复位将数值及标志清零；否则只在 take=1 的上升沿同时采样两路，
结果当沿后可用。未采样时数值和标志都保持。calibrate=0 时原样记录 raw，clip 清零；
calibrate=1 时以无符号数相减，负结果输出零并置 clip，非负结果原样输出且 clip 清零，恰好相等不算负。""",
        inputs=dict(rst=1, take=1, calibrate=1, raw_a=9, raw_b=9, dark_a=9, dark_b=9),
        outputs=dict(value_a=9, value_b=9, clip_a=1, clip_b=1),
        start={"top.xum": top, "pedestal.xum": leaf},
        solution={"top.xum": connect("dark_a", "dark_b"), "pedestal.xum": calibrated},
        mutant={"top.xum": connect("dark_b", "dark_a"), "pedestal.xum": calibrated},
        vectors=optical_vectors, max_state=20,
        wiring={"top.left.reading": ("input", 9, "raw_a"),
                "top.right.reading": ("input", 9, "raw_b")},
    )


def reservation_vectors(case):
    # (commit, strict, x, y, clear_bits); public clears target earlier collisions.
    operations = [
        (1, 0, 5, 13, 0),
        (1, 1, 3, 6, 0),
        (0, 1, 15, 15, 4),
        (1, 1, 8, 9, 2),
        (1, 1, 5, 10, 0),
        (1, 0, 13, 3, 8),
        (0, 0, 0, 0, 1),
    ]
    if case == 1:
        operations.extend((1, 1, 15, 15, mask) for mask in (3, 8, 5, 15))
        operations.extend([(0, 1, 1, 1, 15), (1, 0, 15, 15, 15)])
    if case == 2:
        operations.extend((int(i % 7 != 0), i % 2, i % 16, (i // 3) % 16, i % 16)
                          for i in range(51))
    stimuli = [dict(rst=1, commit=1, strict=1, x=7, y=7, ack=0)]
    for i, (commit, strict, x, y, ack) in enumerate(operations):
        stimuli.append(dict(rst=int(i == 26), commit=commit, strict=strict, x=x, y=y, ack=ack))

    def advance(old, pins):
        gx = gy = 0
        flags = old["blocked"] & ~pins["ack"]
        for k in range(4):
            lane = 1 << k
            if not pins["commit"]:
                continue
            if pins["strict"] and pins["x"] & pins["y"] & lane:
                flags |= lane
            elif pins["x"] & lane:
                gx |= lane
            elif pins["y"] & lane:
                gy |= lane
        return dict(grant_x=gx, grant_y=gy, blocked=flags)

    return rows(stimuli, dict(grant_x=0, grant_y=0, blocked=0),
                lambda result, pins: result, advance)


def reservation():
    top = """module top(
    in clk: clock, in rst: bit, in commit: bit, in strict: bit,
    in x: uint[4], in y: uint[4], in ack: uint[4],
    out grant_x: uint[4], out grant_y: uint[4], out blocked: uint[4]
) {
    sync rising(clk) reset high(rst) {
        reg gx: uint[4] = 0
        reg gy: uint[4] = 0
        reg sticky: uint[4] = 0
        // BEGIN policy
        inst chooser = lane_policy(a = x, b = y, exclusive = 0)
        next sticky = 0
        // END policy
        next gx = commit ? chooser.ga : 0
        next gy = commit ? chooser.gb : 0
        drive grant_x = gx
        drive grant_y = gy
        drive blocked = sticky
    }
}
"""
    leaf = """module lane_policy(
    in a: uint[4], in b: uint[4], in exclusive: bit,
    out ga: uint[4], out gb: uint[4], out clash: uint[4]
) {
    let ones: uint[4] = 15
    // BEGIN grants
    drive ga = a
    drive gb = b & (a ^ ones)
    drive clash = 0
    // END grants
}
"""
    strict = leaf.replace("""    drive ga = a
    drive gb = b & (a ^ ones)
    drive clash = 0""", """    let conflict = exclusive ? (a & b) : 0
    drive ga = a & (conflict ^ ones)
    drive gb = b & (a ^ ones)
    drive clash = conflict""")
    record = top.replace("exclusive = 0", "exclusive = strict").replace(
        "        next sticky = 0", """        let mask: uint[4] = 15
        let denied = commit ? chooser.clash : 0
        next sticky = (sticky & (ack ^ mask)) | denied""")
    lost = record.replace("(sticky & (ack ^ mask)) | denied", "(sticky | denied) & (ack ^ mask)")
    return Task(
        name="lane_reservation", kind="add",
        prompt="""给四条独立资源通道增加严格预订和粘滞碰撞记录。保持 chooser 组合实例、顶层寄存器与全部端口。
chooser.a、b、exclusive 分别直连 x、y、strict。在 lane_policy 中按位裁决：只有一方请求时授权该方；
两方都请求时普通模式仅授权 x，严格模式双方都拒绝并置对应 clash 位。其余 clash 位为零。
同步高复位清零全部状态。每个非复位上升沿，commit=1 时寄存两组授权，否则授权清零；
blocked 每沿先按 ack 的 1 位清除历史记录，再叠加本次已提交的 clash；同位同时清除和新碰撞时保留新碰撞。
没有 commit 时仍响应 ack。所有输出均为沿后更新的寄存值。""",
        inputs=dict(rst=1, commit=1, strict=1, x=4, y=4, ack=4),
        outputs=dict(grant_x=4, grant_y=4, blocked=4),
        start={"top.xum": top, "lane_policy.xum": leaf},
        solution={"top.xum": record, "lane_policy.xum": strict},
        mutant={"top.xum": lost, "lane_policy.xum": strict},
        vectors=reservation_vectors, max_state=12,
        wiring={"top.chooser.a": ("input", 4, "x"), "top.chooser.b": ("input", 4, "y")},
    )


def scan_vectors(case):
    # Only accepted pixels may end a line; EOL on idle cycles is deliberately exercised.
    stream = [
        (1, 5, 0), (0, 7, 0), (1, 0, 1), (1, 3, 1), (1, 11, 0), (1, 12, 0),
        (1, 0, 0), (1, 15, 0), (0, 8, 0), (1, 14, 1), (0, 2, 0), (1, 1, 0),
    ]
    if case == 1:
        stream.extend([(0, 15, 1), (1, 8, 0), (1, 4, 1), (1, 2, 1), (0, 3, 1)])
    if case == 2:
        stream.extend((int(i % 4 != 1), (i * 7) % 16, int(i % 7 in (0, 1, 5)))
                      for i in range(65))
    stimuli = [dict(rst=1, put=1, pixel=15, eol=1)]
    for i, (put, pixel, end) in enumerate(stream):
        stimuli.append(dict(rst=int(i in (15, 46)), put=put, pixel=pixel, eol=end))

    def advance(old, pins):
        partial, word, _, _ = old
        if not pins["put"]:
            return partial, word, 0, 0
        sequence = partial + (pins["pixel"],)
        if len(sequence) == 2 or pins["eol"]:
            return (), sum(x << (4 * i) for i, x in enumerate(sequence)), 1, pins["eol"]
        return sequence, word, 0, 0

    def observe(current, pins):
        partial, word, valid, end = current
        return dict(data_out=word, valid_out=valid, last_out=end, pending=int(bool(partial)))

    return rows(stimuli, ((), 0, 0, 0), observe, advance)


def scan():
    top = """module top(
    in clk: clock, in rst: bit, in put: bit, in pixel: uint[4], in eol: bit,
    out data_out: uint[8], out valid_out: bit, out last_out: bit, out pending: bit
) {
    sync rising(clk) reset high(rst) {
        // BEGIN scan
        inst writer = pack_two(clk = clk, rst = rst, put = put, pixel = pixel, tail = 0)
        // END scan
        drive data_out = writer.word
        drive valid_out = writer.valid
        drive last_out = writer.last
        drive pending = writer.partial
    }
}
"""
    leaf = """module pack_two(
    in clk: clock, in rst: bit, in put: bit, in pixel: uint[4], in tail: bit,
    out word: uint[8], out valid: bit, out last: bit, out partial: bit
) {
    sync rising(clk) reset high(rst) {
        reg have: bit = 0
        reg saved: uint[4] = 0
        reg result: uint[8] = 0
        reg ready_q: bit = 0
        reg end_q: bit = 0
        // BEGIN packing
        let complete = put & have
        next have = put ? !have : have
        next saved = (put & !have) ? pixel : saved
        next result = complete ? cat(pixel, saved) : result
        next ready_q = complete
        next end_q = 0
        // END packing
        drive word = result
        drive valid = ready_q
        drive last = end_q
        drive partial = have
    }
}
"""
    packed = leaf.replace("""        let complete = put & have
        next have = put ? !have : have""", """        let complete = put & (have | tail)
        let pad: uint[4] = 0
        let assembled = have ? cat(pixel, saved) : cat(pad, pixel)
        next have = put ? (!have & !tail) : have""").replace(
        "next result = complete ? cat(pixel, saved) : result",
        "next result = complete ? assembled : result").replace(
        "next end_q = 0", "next end_q = put & tail")
    lost = packed.replace("next have = put ? (!have & !tail) : have",
                          "next have = tail ? 0 : (put ? !have : have)")
    connected = top.replace("tail = 0", "tail = eol")
    return Task(
        name="pixel_line_packing", kind="add",
        prompt="""为四位像素打包器增加变长行的结束标记。保留 writer 实例、接口和原有寄存器，顶层将 eol 直连到 tail。
每个上升沿：同步高复位清掉全部状态；否则仅 put=1 时接收一个像素，eol 仅在接收时有效。
同一行的第一个像素放在输出低四位，第二个放在高四位；每凑齐一对当沿后输出。
行末不足两个时也在该沿后输出，缺失的高四位填零，下一行从空开始。
valid_out 表示本沿输出了一个字节；last_out 表示这个字节结束了该行。没有输出时两者清零、
data_out 保留最近的字节，未凑对的像素也不能因空拍而丢弃。pending 表示沿后仍有未输出的像素。""",
        inputs=dict(rst=1, put=1, pixel=4, eol=1),
        outputs=dict(data_out=8, valid_out=1, last_out=1, pending=1),
        start={"top.xum": top, "pack_two.xum": leaf},
        solution={"top.xum": connected, "pack_two.xum": packed},
        mutant={"top.xum": connected, "pack_two.xum": lost},
        vectors=scan_vectors, max_state=15,
        wiring={"top.writer.put": ("input", 1, "put"), "top.writer.pixel": ("input", 4, "pixel")},
    )


def tasks():
    return [optical(), reservation(), scan()]
