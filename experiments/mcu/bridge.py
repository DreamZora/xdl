"""Independent AXI4-Lite to APB schedule, model and pin checks."""
from ..axi_lite import protocol
from ..interconnect.model import DEVICE, MASTER, REQUEST


COMMAND = dict(pwrite=1, paddr=32, pwdata=32, pstrb=4, pprot=3)
INPUTS = dict(MASTER, pready=1, pslverr=1, prdata=32, rst=1)
OUTPUTS = dict(DEVICE, psel=1, penable=1, **COMMAND)
GRAPH = {"AxiApb": {"box": "AxiInbox"}, "AxiInbox": {}}
IDLE = dict.fromkeys(INPUTS, 0)


class Bridge:
    """Retain each accepted beat through the upstream response handshake."""
    def __init__(self):
        self._reset()

    def _reset(self):
        self.beats = {}
        self.prefer_write = False
        self.transfer = {}
        self.reply = {}

    def outputs(self):
        out = dict.fromkeys(OUTPUTS, 0)
        for ch in REQUEST:
            out[ch+"ready"] = int(ch not in self.beats)
        return out | self.transfer | self.reply

    def _issue(self):
        beats = self.beats
        if "aw" in beats and "w" in beats and (self.prefer_write or "ar" not in beats):
            addr, prot = beats["aw"]
            data, mask = beats["w"]
            self.transfer = dict(psel=1, pwrite=1, paddr=addr, pprot=prot, pwdata=data, pstrb=mask)
            self.prefer_write = False
        elif "ar" in beats:
            addr, prot = beats["ar"]
            self.transfer = dict(psel=1, paddr=addr, pprot=prot)
            self.prefer_write = True

    def step(self, inputs):
        if not INPUTS.keys() <= inputs.keys():
            raise ValueError(f"missing bridge pins: {sorted(INPUTS.keys() - inputs.keys())}")
        old = self.outputs()
        if inputs["rst"]:
            self._reset()
            return inputs, self.outputs(), old

        if self.reply:
            if old["bvalid"] and inputs["bready"]:
                del self.beats["aw"], self.beats["w"]
                self.reply = {}
            elif old["rvalid"] and inputs["rready"]:
                del self.beats["ar"]
                self.reply = {}
        elif self.transfer:
            if not old["penable"]:
                self.transfer["penable"] = 1
            elif inputs["pready"]:
                code = 2 if inputs["pslverr"] else 0
                if old["pwrite"]:
                    self.reply = dict(bvalid=1, bresp=code)
                else:
                    self.reply = dict(rvalid=1, rresp=code, rdata=0 if code else inputs["prdata"])
                self.transfer = {}
        else:
            self._issue()

        # Only beats present before this edge can win the grant above.
        for ch, fields in REQUEST.items():
            if old[ch+"ready"] and inputs[ch+"valid"]:
                self.beats[ch] = tuple(inputs[p] for p in fields)
        return inputs, self.outputs(), old


def check_apb(rows):
    """Check pre-edge pins, even when both APB peers live inside a larger DUT."""
    pending = None
    reads = writes = errors = setups = cancelled = stalls = wait = longest = 0
    reset_seen = False
    n = 0
    for n, (inputs, _, before) in enumerate(rows, 1):
        if protocol._pin(inputs, "rst", n):
            cancelled += int(pending is not None)
            pending = None
            reset_seen = True
            continue
        if not reset_seen or before is None:
            raise ValueError(f"sample {n}: missing initial reset or pre-edge APB pins")
        pins = inputs | before
        selected = protocol._pin(pins, "psel", n)
        access = protocol._pin(pins, "penable", n)
        command = {p: protocol._pin(pins, p, n, w) for p, w in COMMAND.items()}
        if pending is None:
            if access:
                raise ValueError(f"sample {n} penable: access without setup")
            if not selected:
                if any(command.values()):
                    raise ValueError(f"sample {n}: nonzero APB command while idle")
                continue
            if not command["pwrite"] and (command["pstrb"] or command["pwdata"]):
                raise ValueError(f"sample {n}: read with nonzero pstrb or pwdata")
            setups += 1
            pending = command
            wait = 0
            continue
        if not (selected and access):
            raise ValueError(f"sample {n}: expected APB access after setup or wait")
        for name in COMMAND:
            if pending[name] != command[name]:
                raise ValueError(f"sample {n} {name}: APB command changed before completion")
        if not protocol._pin(pins, "pready", n):
            wait += 1
            stalls += 1
            longest = max(longest, wait)
            continue
        # The responder's error and data are meaningful only at completion.
        error = protocol._pin(pins, "pslverr", n)
        errors += error
        if command["pwrite"]:
            writes += 1
        else:
            if not error:
                protocol._pin(pins, "prdata", n, 32)
            reads += 1
        pending = None

    if not reset_seen or pending is not None:
        raise ValueError(f"sample {n}: empty or unfinished APB trace")
    return dict(setups=setups, reads=reads, writes=writes, errors=errors, stalls=stalls,
                longest_stall=longest, cancelled=cancelled)


# A small behavioral target for the isolated bridge only. It has one word,
# a read-clear alias, and no other valid offsets. No MCU decoder is consulted.
DATA, CLEAR = 0x1000, 0x1004
FAULT = 0xFFFFFFFD
RESET = dict(rst=1, pready=1, bready=1, rready=1)


def _service(channel, data=0, *, wait=0, hold=0, error=0):
    """Open-loop grant, setup, access and AXI response slots."""
    yield {}
    # PREADY already high at setup must not complete the request early.
    yield dict(pready=1, pslverr=1, prdata=0xBAD0)
    for i in range(wait):
        yield dict(pslverr=1-error, prdata=0xBAD1+i)
    yield dict(pready=1, pslverr=error, prdata=data)
    for i in range(hold):
        yield dict(pready=1, pslverr=1-error, prdata=0xFFFF-i)
    yield {channel+"ready": 1}


def _stimulus():
    aw = dict(awvalid=1, awaddr=DATA, awprot=7)
    w = dict(wvalid=1, wdata=0xDEADBEEF, wstrb=15)
    ar = dict(arvalid=1, araddr=DATA, arprot=4)
    yield RESET
    # Both directions are eligible. Read first at reset.
    yield aw | w | ar
    yield from _service("r", wait=1)
    yield from _service("b", hold=2)

    # Hold a second AR throughout the first R stall, then take the first
    # available slot. It must see the cleared image exactly once.
    yield dict(ar, araddr=CLEAR)
    clear = list(_service("r", 0xDEADBEEF, wait=9, hold=7))
    for i, row in enumerate(clear):
        yield row if i < len(clear)-8 else row | ar
    yield ar
    yield from _service("r")

    # Both directions again. This time a write must precede the read.
    yield aw | dict(w, wdata=0xCAFE) | ar
    yield from _service("b")
    yield from _service("r", 0xCAFE)

    # A lone AW cannot block AR. Complete W while the read is stalled.
    yield dict(aw, awaddr=FAULT)
    yield dict(ar, araddr=FAULT)
    failed = list(_service("r", 0xFFFFFFFF, error=1, wait=3, hold=2))
    failed[3].update(w)
    yield from failed
    yield from _service("b", error=1, wait=4, hold=3)
    yield ar
    yield from _service("r", 0xCAFE)

    # Sweep every lane mask, including the all-zero no-op. Vary both
    # address/data order and protection bits. The oracle checks bytes.
    image = 0xCAFE
    for mask in range(16):
        word = 0xA55AC33C ^ (mask * 0x11111111)
        a = dict(aw, awprot=mask % 8)
        d = dict(w, wdata=word, wstrb=mask)
        yield from ((a | d,), (a, {}, d), (d, {}, a))[mask % 3]
        yield from _service("b", wait=mask % 4, hold=mask % 3)
        lanes = sum(255 << (8*i) for i in range(4) if mask & (1 << i))
        image = (image & ~lanes) | (word & lanes)
        yield dict(ar, arprot=7-mask % 8)
        yield from _service("r", image)

    # Hold both halves of the next write through the B handshake. They
    # must be accepted together on the following edge, with fresh payload.
    yield aw | w
    next_write = dict(aw | w, awprot=1, wdata=0x31415926)
    for row in _service("b", hold=3):
        yield row | next_write
    yield next_write
    yield from _service("b")
    yield ar
    yield from _service("r", 0x31415926)

    # Reset at a half-write, grant, setup, wait, completion, or blocked reply.
    # A transfer already completed at the target remains in the event counts.
    for half in (aw, w):
        yield half
        yield RESET
    for count in range(6):
        yield aw | w
        yield from list(_service("b", wait=1, hold=2))[:count]
        yield RESET
    yield ar
    yield from _service("r")
    yield {}


def audit(rows):
    """Reconstruct the APB effects and each AXI reply from observed handshakes."""
    axi = protocol.check(rows)
    apb = check_apb(rows)
    writes = clears = 0
    masks = set()
    word = bytearray(4)
    beats = {}
    silence = dict(bvalid=0, bresp=0, rvalid=0, rresp=0, rdata=0)
    reply = {}
    for n, (pins, after, before) in enumerate(rows, 1):
        if pins["rst"]:
            word[:] = bytes(4)
            beats.clear()
            reply.clear()
            continue
        if reply and before["psel"]:
            raise ValueError(f"sample {n}: new APB transfer before AXI response delivery")
        if (before["bvalid"] and pins["bready"]) or (before["rvalid"] and pins["rready"]):
            reply.clear()
        if before["psel"] and not before["penable"]:
            channels = ("aw", "w") if before["pwrite"] else ("ar",)
            for ch in channels:
                if ch not in beats:
                    raise ValueError(f"sample {n}: APB setup without prior {ch} handshake")
            expected = (*beats.pop("aw"), *beats.pop("w")) if before["pwrite"] else (
                *beats.pop("ar"), 0, 0)
            command = tuple(before[p] for p in ("paddr", "pprot", "pwdata", "pstrb"))
            if command != expected:
                raise ValueError(f"sample {n}: APB expected {expected}, got {command}")
        if before["psel"] and before["penable"] and pins["pready"]:
            addr, write = before["paddr"], before["pwrite"]
            error = int(addr != DATA and (addr != CLEAR or write))
            if error != pins["pslverr"]:
                raise ValueError(f"sample {n} pslverr: wrong target response")
            data = 0
            if not error and write:
                mask = before["pstrb"]
                masks.add(mask)
                for i, byte in enumerate(before["pwdata"].to_bytes(4, "little")):
                    if mask & (1 << i):
                        word[i] = byte
                writes += int(mask != 0)
            elif not error:
                data = int.from_bytes(word, "little")
                if pins["prdata"] != data:
                    raise ValueError(f"sample {n} prdata: expected {data:#x}")
                if addr == CLEAR:
                    word[:] = bytes(4)
                    clears += 1
            reply = (dict(bvalid=1, bresp=2*error) if write else
                     dict(rvalid=1, rresp=2*error, rdata=data))
        for p, v in (silence | reply).items():
            if after[p] != v:
                raise ValueError(f"sample {n} {p}: expected {v}, got {after[p]}")
        for ch, names in REQUEST.items():
            if pins[ch+"valid"] and before[ch+"ready"]:
                beats[ch] = tuple(pins[p] for p in names)
    if beats or clears != 1 or len(masks) != 16:
        raise ValueError(f"APB coverage: pending {beats}, clears {clears}, masks {len(masks)}")
    return dict(samples=len(rows), apb=apb, axi=axi,
                effects=dict(clears=clears, writes=writes, masks=len(masks)))


def suite():
    bridge = Bridge()
    rows = [bridge.step(IDLE | pins) for pins in _stimulus()]
    return rows, audit(rows)
