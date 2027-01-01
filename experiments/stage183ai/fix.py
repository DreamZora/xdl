"""Repair tasks at producer/consumer, driver/scoreboard and target/logic boundaries."""
from random import Random

from .task import Task, rows


# Keep packing outside the generated chain. Pin origins and extension choices are
# part of the task, not a license to rewrite an incorrect expected trace.
RELAY = {"top": "relay", "chain": {
    "payload": {"source": "producer.xum", "port": "q"},
    "clock": "clk", "reset": "rst", "max_state": 18,
    "steps": [{"name": name, "component": "std.stream.slot", "max_state": 9}
              for name in ("front", "back")],
}}


def meter_vectors(case):
    # Accepted (instrument, reading) pairs are indivisible while stalled.
    visits = [
        (1, 0, 1, 0), (1, 1, 0, 0), (1, 1, 0, 1), (0, 1, 1, 0),
        (0, 1, 1, 1), (1, 5, 0, 1), (1, 3, 0, 0), (1, 3, 0, 1),
    ]
    rng = Random(460 + case)
    if case:
        visits += [(1, 113, 1, 1), (1, 95, 0, 0), (1, 95, 0, 1)]
        visits += [(1, 120, 1, 0)] * 22 + [(0, 0, 0, 1)] * 3
        visits += [(rng.randrange(2), rng.randrange(128), rng.randrange(2), rng.randrange(2))
                   for _ in range(96 * case)]
    stimulus = [dict(rst=1, put=0, reading=0, instrument=0, pop=0)]
    for i, (put, reading, instrument, pop) in enumerate(visits):
        stimulus.append(dict(rst=int(i in (47, 71)), put=put, reading=reading,
                             instrument=instrument, pop=pop))

    def observe(slots, pin):
        _, back = slots
        tag, value = back if back is not None else (0, 0)
        return dict(word=tag * 128 + value, ready=int(None in slots or pin["pop"]),
                    valid=int(back is not None), seen=tag, magnitude=value)

    def advance(slots, pin):
        front, back = slots
        if back is None or pin["pop"]:
            front, back = None, front
        if front is None and pin["put"]:
            front = (pin["instrument"], pin["reading"])
        return front, back

    return rows(stimulus, (None, None), observe, advance)


def meter():
    top = """module top(in clk: clock, in rst: reset,
           in put: bit @tx, in reading: uint[7] @tx, in instrument: bit @tx, in pop: bit @tx,
           out ready: bit @tx, out valid: bit @tx, out word: uint[8] @tx,
           out seen: bit @tx, out magnitude: uint[7] @tx) {
    struct Report { tag: bit, value: uint[7] }
    domain tx = rising(clk) reset sync high(rst)
    sync tx {
        inst make = producer(tag = instrument, value = reading)
        inst buffer = relay(clk = clk, rst = rst, src.data = make.q,
                            src.valid = put, dst.ready = pop)
        let restored = buffer.dst.data
        // BEGIN observe
        drive seen = instrument
        drive magnitude = reading
        // END observe
        drive word = pack(restored)
        drive valid = buffer.dst.valid
        drive ready = buffer.src.ready
    }
}
"""
    producer = """module producer(in tag: bit, in value: uint[7], out q: Report) {
    struct Report { tag: bit, value: uint[7] }
    // BEGIN compose
    drive q = Report(tag = !tag, value = value)
    // END compose
}
"""
    solution = {
        "producer.xum": producer.replace("tag = !tag", "tag = tag"),
        "top.xum": top.replace("seen = instrument", "seen = restored.tag")
                      .replace("magnitude = reading", "magnitude = restored.value"),
    }
    return Task(
        name="meter_relay", kind="fix",
        prompt="""双仪表记录穿过由 producer.q 的类型生成的双级 relay 后丢失来源。
producer 须组合构造 Report，将原始 tag 放在最高位、七位 value 原样保留；输出端 seen、
magnitude 必须直接读缓冲后记录的 tag、value 字段，不可读正在变化的入口。word 已固定，
出口空时全零。不能自行打包替换内部类型或改动插槽时序。串联两个单槽寄存级，
无旁路、无阻塞时接收后的下一上升沿后数据可见。任一槽空或 pop 为 1 时入口就绪；
同步高复位清空，否则在 clk 上升沿前按 put 与 ready 接受，按 valid 与 pop 取走，
可同沿替换。保持实例和所有接口。relay.xum 每次由题面所给 chain.json 按实际端点生成。""",
        inputs=dict(rst=1, put=1, reading=7, instrument=1, pop=1),
        outputs=dict(ready=1, valid=1, word=8, seen=1, magnitude=7),
        start={"top.xum": top, "producer.xum": producer}, solution=solution,
        mutant={**solution, "producer.xum": solution["producer.xum"].replace(
            "value = value", "value = value & 63")},
        vectors=meter_vectors, max_state=18, typed=True,
        wiring={"top.seen": ("drive", 1, ("bit_at", 7, "restored")),
                "top.magnitude": ("drive", 7, ("slice", 6, 0, "restored"))},
    )


FEEDBACK = """seed 183
trace true
clock clk period 2 high 1 first 1
driver cancel_all { drive rst = 1 drive offer = 0 drive token = 0 drive grant = 0 }
driver reply {
    // BEGIN respond
    drive grant = 0
    // END respond
}
phase 2 { use cancel_all }
phase 2 { drive rst = 0 drive offer = 1 drive token = 91 drive grant = 0 }
phase 2 { drive rst = 0 drive offer = 0 drive token = 9 drive grant = 0 }
phase 2 {
    drive rst = 0 drive offer = 0 drive token = 3
    use reply
    on rising(clk)
    expect before.code == 91 & after.busy == 0
}
phase 2 { drive rst = 0 drive offer = 1 drive token = 14 drive grant = 0 }
phase 2 { use cancel_all }
score orders {
    accept (in.token) on rising(clk) when in.offer == 1 & before.ready == 1
    deliver (before.code) on rising(clk) when before.busy == 1 & in.grant == 1
    order fifo
    timeout 4
    cancel in.rst == 1
}
cross response {
    on rising(clk)
    axes (before.busy, in.grant)
    bins [(0,0), (1,0), (1,1)]
    when in.rst == 0
}
"""


def order_vectors(case):
    requests = [(1, 91, 0), (0, 9, 0), (0, 3, 1), (1, 14, 0), (0, 0, 0)]
    if case:
        requests.extend([(1, 77, 0), (1, 11, 1), (0, 12, 0), (0, 0, 1)])
        rng = Random(1830 + case)
        requests.extend((rng.randrange(2), rng.randrange(128), rng.randrange(2)) for _ in range(60))
    stimulus = [dict(rst=1, offer=0, token=0, grant=0)]
    for i, (offer, token, grant) in enumerate(requests):
        stimulus.append(dict(rst=int(i in (4, 41)), offer=offer, token=token, grant=grant))

    def observe(order, pin):
        return dict(code=order if order is not None else 0, busy=int(order is not None),
                    ready=int(order is None or pin["grant"]))

    def advance(order, pin):
        if order is not None and not pin["grant"]:
            return order
        return pin["token"] if pin["offer"] else None

    return rows(stimulus, None, observe, advance)


def order():
    top = """module top(in clk: clock, in rst: bit, in offer: bit, in token: uint[7], in grant: bit,
           out ready: bit, out code: uint[7], out busy: bit) {
    sync rising(clk) reset high(rst) {
        reg pending: bit = 0
        reg saved: uint[7] = 0
        inst view = response(valid = pending, data = saved)
        let take = !pending | grant
        // BEGIN update
        next pending = offer
        next saved = offer ? token : saved
        // END update
        drive ready = take
        drive code = view.code
        drive busy = pending
    }
}
"""
    leaf = """module response(in valid: bit, in data: uint[7], out code: uint[7]) {
    // BEGIN output
    drive code = data
    // END output
}
"""
    solution = {
        "top.xum": top.replace("pending = offer", "pending = take ? offer : pending")
                      .replace("saved = offer ?", "saved = (take & offer) ?"),
        "response.xum": leaf.replace("code = data", "code = valid ? data : 0"),
        "feedback.xumb": FEEDBACK.replace("drive grant = 0\n    // END", "drive grant = prev.busy\n    // END"),
    }
    return Task(
        name="service_cancel", kind="fix",
        prompt="""修复待审批工单的保持、撤销和测试应答。clk 上升沿前，offer & ready 接受 token，
busy & grant 确认旧工单；确认时允许同沿换入下一笔。rst 同步高有效，清空并取消在途项。
等待确认时一直保持工单，满且不确认不能偷换；空闲时 code 必须为 0。
同时修复独立测试 feedback.xumb：第四段调用的 driver reply 中，grant 必须直接跟随上一个 tick 的沿后 busy，
即使用 prev.busy；不能写恒定应答。工单 91 应在期限边界确认，14 被同步复位取消。
保留两模块层次与端口，保持已有寄存器，不改测试的观察点及记账规则。""",
        inputs=dict(rst=1, offer=1, token=7, grant=1), outputs=dict(ready=1, code=7, busy=1),
        start={"top.xum": top, "response.xum": leaf, "feedback.xumb": FEEDBACK},
        solution=solution,
        mutant={**solution, "top.xum": solution["top.xum"].replace(
            "pending = take ? offer : pending", "pending = grant ? 0 : (offer | pending)")},
        vectors=order_vectors, max_state=8, feedback=True,
        wiring={"top.view.data": ("input", 7, "saved")},
    )


def seal_vectors(case):
    # A release at the very end tests the inhibited write and acknowledgement
    # collision after a long quiet period; the public example has no collision.
    stimulus = [dict(rst=1, update=0, command=0, inhibit=0, clear=0)]
    for update, command, inhibit, clear in [(1, 6, 0, 0), (1, 9, 1, 0), (0, 0, 1, 0),
                                            (1, 12, 0, 0), (0, 0, 0, 1)]:
        stimulus.append(dict(rst=0, update=update, command=command, inhibit=inhibit, clear=clear))
    if case:
        count = 4095 if case == 1 else 134
        while len(stimulus) < count:
            t = len(stimulus)
            stimulus.append(dict(rst=int(t == 70), update=int(t % 7 == 2), command=(t*5) % 16,
                                 inhibit=int(t % 7 == 1), clear=int(t % 13 == 1 and t % 7 != 2)))
        stimulus.extend([dict(rst=0, update=1, command=3, inhibit=0, clear=1),
                         dict(rst=0, update=0, command=2, inhibit=1, clear=0)])

    def observe(state, pins):
        return dict(value=state)

    def advance(state, pin):
        if pin["clear"]:
            return 0
        if pin["update"] and not pin["inhibit"]:
            return pin["command"]
        return state

    return rows(stimulus, 0, observe, advance)


PACKAGES = {
    "safe.toml": 'schema=1\nname="safe"\nversion="1.0.0"\nkind="device"\n',
    "field.toml": 'schema=1\nname="field"\nversion="1.0.0"\nkind="device"\n',
    "seal.toml": 'schema=1\nname="seal"\nversion="1.0.0"\nkind="primitive"\n',
    "logic.toml": 'schema=1\nname="logic"\nversion="1.0.0"\nkind="toolchain"\n',
}


def seal():
    top = """module top(in clk: clock, in rst: bit, in update: bit, in command: uint[4],
           in inhibit: bit, in clear: bit, out value: uint[4]) {
    sync rising(clk) reset high(rst) {
        reg held: uint[4] = 0
        inst filter = permit(request = update, inhibited = inhibit)
        // BEGIN update
        next held = filter.allowed ? command : (clear ? 0 : held)
        // END update
        drive value = held
    }
}
"""
    leaf = """module permit(in request: bit, in inhibited: bit, out allowed: bit) {
    // BEGIN guard
    drive allowed = request
    // END guard
}
"""
    manifest = """version = 1
top = "top"
source = "top.xum"
libs = ["permit.xum"]
[target]
# BEGIN board
device = "field.toml"
# END board
primitive = "seal.toml"
toolchain = "logic.toml"
"""
    solution = {
        "top.xum": top.replace("filter.allowed ? command : (clear ? 0 : held)",
                               "clear ? 0 : (filter.allowed ? command : held)"),
        "permit.xum": leaf.replace("allowed = request", "allowed = request & !inhibited"),
        "xumi.toml": manifest.replace('"field.toml"', '"safe.toml"'),
    }
    return Task(
        name="sealed_valve", kind="fix",
        prompt="""修复远程阀门的未授权更新，并纠正工程的目标包选择。xumi.toml 中 device 必须选择 safe.toml，
保持现有 primitive 和 toolchain 路径，目标包只核验身份，不运行外部任务。
permit.allowed 实时表示 request 为 1 且 inhibited 为 0。顶层保持现有实例连接；
高有效同步复位优先，其次 clear，无论是否允许更新都清零。否则仅当 filter.allowed
为 1 的 clk 上升沿保存 command，其余保持。所有输出为沿后寄存值。""",
        inputs=dict(rst=1, update=1, command=4, inhibit=1, clear=1), outputs=dict(value=4),
        start={"top.xum": top, "permit.xum": leaf, "xumi.toml": manifest},
        solution=solution, mutant={**solution, "top.xum": top},
        vectors=seal_vectors, max_state=4, target=PACKAGES,
        wiring={"top.filter.inhibited": ("input", 1, "inhibit")},
    )


def tasks():
    return [meter(), order(), seal()]
