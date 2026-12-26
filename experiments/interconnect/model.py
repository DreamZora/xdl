"""Pin oracle for the single shared AXI4-Lite issue slot.

The address ranges are supplied by each experiment, independent of the RTL
generator. Queues keep their accepted beats until the original caller takes
the response. Only the service in progress may touch a target.
"""
from dataclasses import dataclass

REQUEST = {"aw": ("awaddr", "awprot"), "w": ("wdata", "wstrb"), "ar": ("araddr", "arprot")}
MASTER = dict(awvalid=1, awaddr=32, awprot=3, wvalid=1, wdata=32, wstrb=4,
              bready=1, arvalid=1, araddr=32, arprot=3, rready=1)
DEVICE = dict(awready=1, wready=1, bvalid=1, bresp=2, arready=1,
              rvalid=1, rdata=32, rresp=2)


@dataclass
class _Service:
    owner: int
    target: int | None
    response: str
    unsent: set[str]
    reply: dict | None = None


class Fabric:
    def __init__(self, masters, windows, mode="rr"):
        self.windows = [range(base, base + size) for base, size in windows]
        if masters not in (1, 2) or mode not in ("rr", "fixed") or not self.windows:
            raise ValueError("expected one or two masters, at least one target, and rr or fixed")
        for i, region in enumerate(self.windows):
            if not region or region.start < 0 or region.stop > 1 << 32:
                raise ValueError(f"s{i}: invalid byte window")
            if any(old.start in region or region.start in old for old in self.windows[:i]):
                raise ValueError(f"s{i}: overlapping byte windows")
        self.masters = masters
        self.mode = mode
        self.inputs = {"rst": 1}
        self.widths = {}
        for prefix, count, ins, outs in (("m", masters, MASTER, DEVICE),
                                         ("s", len(self.windows), DEVICE, MASTER)):
            for i in range(count):
                self.inputs.update({f"{prefix}{i}_{p}": w for p, w in ins.items()})
                self.widths.update({f"{prefix}{i}_{p}": w for p, w in outs.items()})
        self._idle = dict.fromkeys(self.widths, 0)
        self._reset()

    def _reset(self):
        self.buffers = [{} for _ in range(self.masters)]
        self.prefer_write = [False] * self.masters
        self.first = 0
        self.active = None

    def grant(self):
        """Upcoming grant (owner, write, raw byte address), unless reset wins."""
        if self.active is not None:
            return None
        for i in range(self.masters):
            owner = (self.first + i) % self.masters
            beats = self.buffers[owner]
            if "aw" in beats and "w" in beats and ("ar" not in beats or self.prefer_write[owner]):
                return owner, True, beats["aw"]["awaddr"]
            if "ar" in beats:
                return owner, False, beats["ar"]["araddr"]
        return None

    def outputs(self):
        out = self._idle.copy()
        for i, beats in enumerate(self.buffers):
            for ch in REQUEST:
                out[f"m{i}_{ch}ready"] = int(ch not in beats)
        job = self.active
        if job is not None:
            if job.reply is not None:
                out.update({f"m{job.owner}_{p}": v for p, v in job.reply.items()})
            elif job.unsent:
                for ch in job.unsent:
                    out[f"s{job.target}_{ch}valid"] = 1
                    for p, value in self.buffers[job.owner][ch].items():
                        out[f"s{job.target}_{p}"] = value
            else:
                out[f"s{job.target}_{job.response}ready"] = 1
        return out

    def _issue(self, owner, write, addr):
        if self.mode == "rr":
            self.first = (owner + 1) % self.masters
        self.prefer_write[owner] = not write
        target = next((i for i, region in enumerate(self.windows) if addr in region), None)
        self.active = _Service(owner, target, "b" if write else "r",
                               {"aw", "w"} if write else {"ar"})
        if target is None:
            self.active.reply = dict(bvalid=1, bresp=3) if write else dict(rvalid=1, rresp=3, rdata=0)

    def _advance(self, pins):
        job = self.active
        ch = job.response
        prefix = f"s{job.target}_"
        if job.reply is not None:
            if pins[f"m{job.owner}_{ch}ready"]:
                for beat in (("aw", "w") if ch == "b" else ("ar",)):
                    del self.buffers[job.owner][beat]
                self.active = None
        elif job.unsent:
            job.unsent = {beat for beat in job.unsent if not pins[prefix + beat + "ready"]}
        elif pins[prefix + ch + "valid"]:
            fields = ("bvalid", "bresp") if ch == "b" else ("rvalid", "rresp", "rdata")
            job.reply = {p: pins[prefix + p] for p in fields}

    def step(self, inputs):
        """Return stimulus, post-edge outputs and pre-edge outputs, in that order."""
        if not self.inputs.keys() <= inputs.keys():
            raise ValueError(f"missing input pins: {sorted(self.inputs.keys() - inputs.keys())}")
        before = self.outputs()
        if inputs["rst"]:
            self._reset()
        else:
            choice = self.grant()
            # A new beat cannot win this edge's grant. A response taken on this
            # edge cannot free a slot in time for a replacement beat either.
            for i, beats in enumerate(self.buffers):
                for ch, fields in REQUEST.items():
                    if ch not in beats and inputs[f"m{i}_{ch}valid"]:
                        beats[ch] = {p: inputs[f"m{i}_{p}"] for p in fields}
            if choice is not None:
                self._issue(*choice)
            elif self.active is not None:
                self._advance(inputs)
        return inputs, self.outputs(), before
