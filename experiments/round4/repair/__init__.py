"""Precommitted source and independent model for the eight paired assignments."""
from itertools import product
from pathlib import Path
from random import Random

from ...evidence import read_bytes
from ...example_history import ROOT as HISTORY

HERE = Path(__file__).resolve().parent
ORDER = ("mask-plain", "bus-trace", "sign-plain", "last-trace",
         "mask-trace", "bus-plain", "sign-trace", "last-plain")
PROMPTS = {
    "mask": """修复 CPU 到 32 位小端存储端口的组合接线与写掩码。width_code 为 0、1、2 时分别写 1、2、4 个字节，3 非法。offset 是字内字节地址。要求自然对齐。错位及非法均不发请求。Mask 给出无条件合法判定与四位选通，从低字节开始按 offset 左移。Place 把 data 低位有效字节放在对应通道，其余字节清零。Store 在 valid 且合法时令 offer 为 1，输出相应选通和数据，等待期间也必须有效。否则三项全零。fire 只在 offer 且 ready 时有效。""",
    "bus": """修复两个独立写通道的配对。地址和数据各由一个 Slot 缓存，接收与交付均按沿前 valid 且 ready 判定。空槽可入，满槽只在本拍交付时可入，此时沿后保留替换进来的新项。Join 在两个槽都有值时给出 offer 和成对的地址、数据，即使 sink_ready 为 0 也不能撤销。没有完整一对时，offer、地址和数据全零。take 仅在 offer 且 sink_ready 时有效，同拍取出双方。Pair 保留两个独立槽，无组合直通。同步高复位清空并优先于接收，沿前输出只反映原状态和当前输入，不额外按 rst 屏蔽。""",
    "sign": """修复组合二行二列乘加阵列。每个 8 位输入都是二补码有符号数，16 位乘积由 Mul8 提供。Dot 计算 x*a+y*b，两个乘积均须作为有符号数扩到 17 位再相加。Tile 的 row0 和 row1 分别是向量 (x,y) 与矩阵第 0 行 (a,b)、第 1 行 (c,d) 的点积。两个输出均为 17 位二补码原始位型，不饱和、不舍位。保持两行各一个 Dot，每个 Dot 两个乘法器。""",
    "last": """修复四字节帧读取。Readout 在空闲且 start 为 1 的上升沿锁存 frame，沿后立即呈现最低字节。Cursor 忙时忽略新 start，只有沿前 valid 且 ready 才能前进。停顿须保留当前数据和 last。依次输出四个字节，最后一个字节是最高字节，last 在其有效期间保持 1。done 仅在最后一字节本拍被接受时为 1，不延迟。最后一次交付沿后为空闲，下个沿才可装新帧。空闲时 valid、last、done、data 为零。同步高复位优先，沿前不额外按 rst 屏蔽。""",
}
MODULES = {
    "mask": ("Store", "Mask", "Place"),
    "bus": ("Pair", "Slot", "Join"),
    "sign": ("Tile", "Dot", "Mul8"),
    "last": ("Readout", "Cursor", "SelectByte"),
}


# The sealed tasks are keyed by the filenames in the original submission.
FREEZE_REVISION = "f44065b16e7acfdb68129aaf57cbf55a62d724684312e9b1c611839b92409356"


def material(task, *, sealed=False):
    files = {}
    for name in MODULES[task]:
        if sealed:
            path = "examples/mac" if name == "Mul8" else "experiments/round4/repair/sources"
            files[name+".xdl"] = read_bytes(FREEZE_REVISION, f"{path}/{name}.xdl").decode()
        else:
            path = HISTORY/"examples/mac/Mul8.xdl" if name == "Mul8" else HERE/"sources"/(name+".xum")
            files[name+".xum"] = path.read_text()
    return files


def command(task, *, sealed=False):
    top, *children = MODULES[task]
    suffix = ".xdl" if sealed else ".xum"
    return [top+suffix, *[x for name in children for x in ("--lib", name+suffix)]]


def mask(p):
    offset, width = p["offset"], 1 << p["width_code"]
    ok = p["valid"] and width <= 4 and offset % width == 0
    bits = ((1 << (8*width))-1) & p["data"]
    return dict(offer=int(ok), fire=int(ok and p["ready"]),
                strb=((1 << width)-1) << offset if ok else 0,
                payload=bits << (8*offset) if ok else 0)


def sign(p):
    def value(key):
        byte = p[key]
        return byte-256 if byte >= 128 else byte
    return {name: (value("x")*value(a)+value("y")*value(b)) % 131072
            for name, a, b in (("row0", "a", "b"), ("row1", "c", "d"))}


def sequential(task, inputs):
    address, data, frame = [], [], []
    held = {}

    def observe(p):
        if task == "bus":
            offer = int(bool(address and data))
            take = offer & p["sink_ready"]
            return dict(addr_ready=int(not address or take), data_ready=int(not data or take),
                        offer=offer, addr_out=address[0] if offer else 0,
                        data_out=data[0] if offer else 0)
        return dict(valid=int(bool(frame)), last=int(len(frame)==1),
                    done=int(len(frame)==1 and p["ready"]), data=frame[0] if frame else 0)

    for n, pins in enumerate(inputs):
        if task == "bus":
            if pins["rst"]:
                held.clear()
            pins = pins | held
        before = observe(pins)
        if task == "bus":
            held = {k+suffix: pins[k+suffix] for k in ("addr", "data")
                    if not pins["rst"] and pins[k+"_valid"] and not before[k+"_ready"]
                    for suffix in ("_in", "_valid")}
        if pins["rst"]:
            address.clear()
            data.clear()
            frame.clear()
        elif task == "bus":
            if before["offer"] and pins["sink_ready"]:
                address.pop(0)
                data.pop(0)
            for key, queue in (("addr", address), ("data", data)):
                if before[key+"_ready"] and pins[key+"_valid"]:
                    queue.append(pins[key+"_in"])
        elif frame:
            if pins["ready"]:
                frame.pop(0)
        elif pins["start"]:
            frame.extend(pins["frame"].to_bytes(4, "little"))
        row = dict(inputs=pins, expect=observe(pins))
        if n:
            row["before"] = before
        yield row


def vectors(task, hidden):
    rng = Random(0x47197 if hidden else 621)
    if task == "mask":
        words = [0, 0xffffffff, 0x801203ff, 0x11223344] + [rng.getrandbits(32) for _ in range(12)]
        if not hidden:
            words = [0x5a7bcdef]
        for code, offset, valid, ready, word in product(range(4), range(4), range(2), range(2), words):
            p = dict(width_code=code, offset=offset, valid=valid, ready=ready, data=word)
            yield dict(inputs=p, expect=mask(p))
    elif task == "sign":
        pool = (0, 1, 127, 128, 255)
        cases = product(pool, repeat=6) if hidden else [(1, 2, 3, 4, 6, 5), (127, 128, 0, 255, 1, 128)]
        for values in cases:
            p = dict(zip("xyabcd", values))
            yield dict(inputs=p, expect=sign(p))
        for _ in range(1024 if hidden else 12):
            p = {k: rng.randrange(256) for k in "xyabcd"}
            yield dict(inputs=p, expect=sign(p))
    else:
        rows = []
        for n in range(2048 if hidden else 32):
            reset = int(n in (0, 94, 324, 819, 1550))
            if task == "bus":
                av, dv, ready = [(0,0,0),(1,0,0),(0,1,0),(1,1,0),(1,1,1)][n] if n < 5 else (
                    rng.randrange(2), rng.randrange(2), int(n % 23 > 7 and rng.randrange(2)))
                rows.append(dict(rst=reset, addr_valid=av, data_valid=dv, sink_ready=ready,
                                 addr_in=rng.randrange(256), data_in=rng.randrange(65536)))
            else:
                rows.append(dict(rst=reset, start=int(n == 1 or rng.randrange(4)==0),
                                 ready=int(n in (2,3) or n > 5 and rng.randrange(2)),
                                 frame=rng.getrandbits(32)))
        yield from sequential(task, rows)
