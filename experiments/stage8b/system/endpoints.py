"""Exercise address errors and byte writes absent from the real firmware."""
from hashlib import sha256
from types import SimpleNamespace

from ...axi_lite.replay import simulation
from ...stage7a.runner import invoke, success
from ...stage8a.system_netlist import RTL, TARGETS
from ...syntax.verify_rtl import run, yosys_read
from . import EXAMPLES, FORWARD, REVERSE, SCAN, image_text, mcu, vectors_text

# Distinct bytes at both ends make a wrap, reset or swapped enable visible.
INITIAL = bytes((n * 37 + n // 256) % 256 for n in range(mcu.SIZE))


def suite(rom):
    base = mcu.ROM if rom else mcu.RAM
    data = bytearray(INITIAL)
    idle = dict.fromkeys(REVERSE, 0) | dict(arready=1, awready=1, wready=1, probe=0)
    rows = []

    def sample(pins, **reply):
        inputs = dict.fromkeys(FORWARD | SCAN, 0) | dict(rst=0, rready=1, bready=1) | pins
        rows.append((inputs, idle | reply, rows[-1][1] if rows else idle))

    def transaction(address, mask=None, value=0):
        offset = address - base
        allowed = 0 <= offset < len(data) and offset % 4 == 0
        if mask is None:
            word = int.from_bytes(data[offset:offset+4], "little") if allowed else 0
            sample(dict(arvalid=1, araddr=address), rvalid=1, rresp=0 if allowed else 2, rdata=word)
        else:
            if allowed and not rom:
                for lane, byte in enumerate(value.to_bytes(4, "little")):
                    if mask & (1 << lane):
                        data[offset + lane] = byte
            sample(dict(awvalid=1, wvalid=1, awaddr=address, wstrb=mask, wdata=value),
                   bvalid=1, bresp=0 if allowed and not rom else 2)
        sample({})

    sample(dict(rst=1))
    end = base + mcu.SIZE - 4
    for addr in (base, end):
        transaction(addr)
    for mask in range(16):
        # Complement every current byte, including those that must not change.
        value = int.from_bytes(data[-4:], "little") ^ 0xffffffff
        transaction(end, mask, value)
        sample(dict(rst=1))
        transaction(end)
    for addr in (base-4, base+1, end+4):
        transaction(addr)
        transaction(addr, 15, 0xabcdef01)
    sample(dict(rst=1, awvalid=1, wvalid=1, awaddr=base, wstrb=15, wdata=0xdeadbeef))
    for addr in (base, end):
        transaction(addr)
    return rows


def _hardware(work, cmd, design, target):
    from ..system_hw.bench import replay

    text = success(invoke(work, cmd, "--emit", target))
    source = work / (f"input.{target}" if target in RTL else "input.il")
    source.write_text(text)
    read = yosys_read(target, "input") if target in RTL else "read_rtlil input.il; write_verilog -noattr raw.v"
    run(work, "yosys", "-q", "-p", f"{read}; synth -top {design.name} -flatten -noabc; "
        "check -assert; scc -expect 0; select -assert-none t:$mem*; write_verilog -noattr mapped.v",
        timeout=300)
    case = SimpleNamespace(ports=design, rows=design.vectors)
    replay(source if target in RTL else work / "raw.v", case)
    replay(work / "mapped.v", case)
    return sha256(text.encode()).hexdigest()


def run_endpoint(work, compiler, rom, *, hardware=False):
    name, symbol = ("BootRom", "CODE") if rom else ("ScratchRam", "DATA")
    source = EXAMPLES / "storage" / "mcu" / f"{name}.xdl"
    (work / source.name).write_bytes(source.read_bytes())
    (work / "init.hex").write_text(image_text(INITIAL))
    cmd = [compiler, source.name, "--image", f"{symbol}=init.hex"]
    domain = SimpleNamespace(clock="clk", reset="rst", edge="rising", active_high=True,
                             async_sync=False)
    design = SimpleNamespace(name=name, inputs=dict(clk=1, rst=1) | FORWARD | SCAN,
                             outputs=REVERSE | dict(probe=32), domains={"default": domain},
                             latch=None, vectors=suite(rom))
    payload = vectors_text(design)
    (work / "vectors.jsonl").write_text(payload)
    simulation(work, cmd, "interpreter", design.vectors)
    return dict(samples=len(design.vectors), vectors_sha256=sha256(payload.encode()).hexdigest(),
                targets={t: _hardware(work, cmd, design, t) for t in TARGETS} if hardware else {})
