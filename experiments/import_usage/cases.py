"""Per-bit notification sets and a transaction-based signed sample model."""

from dataclasses import dataclass
from pathlib import Path
from random import Random
from types import SimpleNamespace

from ..baselines.runner import interface
from ..syntax.verify_rtl import ROOT

EXAMPLES = Path("examples/imports")
TRIAL = Path("stdlib/trial.xdl")
COMPONENTS = {"XMaskMerge", "XExtend", "XNarrow", "XRoundRobin", "XStored", "XFifo", "XLevelSync"}
MODULES = {
    "Alerts$$Channel": EXAMPLES / "alerts/Channel.xdl",
    "Alerts$$Flags": EXAMPLES / "alerts/detail/Flags.xdl",
    "Samples$$Channel": EXAMPLES / "samples/Channel.xdl",
    "Samples$$Clip": EXAMPLES / "samples/detail/Clip.xdl",
    **{"Trial$$" + name: TRIAL.parent / "trial" / (name + ".xdl") for name in COMPONENTS},
}
FAULTS = {
    "AlarmPanel": (MODULES["Alerts$$Flags"], "next held = updated", "next held = held",
                   (2, "after", "power_pending", 1, 0)),
    "AudioMeter": (EXAMPLES / "AudioMeter.xdl", "audio.valid_out & ready_out", "audio.valid_out",
                   (3, "after", "pending", 0, 1)),
}


def alarm(w):
    full = (1 << w) - 1
    stimuli = [(1, full, 0, full, 0), (0, 1, 0, 0, 0), (0, 1, 1, full, 0),
               (0, 0, 1, 1, full), (0, full, 0, 0, 0), (0, 0, 0, 0, 1),
               (1, full, full, full, full), (0, 0, 0, 0, 0)]
    rng = Random(728)
    stimuli.extend((int(i in (63, 193)), *(rng.getrandbits(w) for _ in range(4))) for i in range(256))
    supply, heat = set(), set()

    def view():
        return dict(power_pending=sum(supply), thermal_pending=sum(heat))

    for reset, power, ack_power, thermal, ack_thermal in stimuli:
        pins = dict(rst=reset, power=power, ack_power=ack_power, thermal=thermal, ack_thermal=ack_thermal)
        before = view()
        for flags, raised, ack in ((supply, power, ack_power), (heat, thermal, ack_thermal)):
            for i in range(w):
                bit = 1 << i
                if ack & bit:
                    flags.discard(bit)
                if raised & bit:
                    flags.add(bit)
            if reset:
                flags.clear()
        yield pins, view(), before


def audio(w, n):
    bound = 1 << (n - 1)
    # Occupied, blocked, replaced, then drained. Positive and negative clips
    # can be independently acknowledged. Include exact bounds and cancellation.
    stimuli = [(1, bound, 1, 0), (0, bound, 0, 0), (0, -bound-1, 0, 0),
               (0, -bound-1, 1, 1), (0, -bound, 1, 0), (0, bound-1, 1, 2),
               (0, None, 1, 1), (0, -bound-1, 1, 0), (1, bound, 1, 0), (0, None, 1, 0)]
    rng = Random(843)
    stimuli.extend((int(i == 95), rng.choice((None, rng.randrange(-(1 << (w-1)), 1 << (w-1)))),
                    rng.randrange(2), rng.randrange(4)) for i in range(256))
    stimuli.extend([(0, None, 1, 0)] * 2)
    offered = buffered = None
    flags = 0

    def view(ready):
        valid = buffered is not None
        value = buffered if valid else 0
        result = max(-bound, min(bound - 1, value))
        return dict(ready_in=int(not valid or ready), valid_out=int(valid),
                    sample_out=result % (1 << n), clipped=int(value != result), pending=flags)

    for reset, value, ready, ack in stimuli:
        if offered is None:
            offered = value
        pins = dict(rst=reset, valid_in=int(offered is not None), sample_in=(offered or 0) % (1 << w),
                    ready_out=ready, ack=ack)
        before = view(ready)
        if reset:
            offered = buffered = None
            flags = 0
        else:
            flags &= ~ack
            if ready and buffered is not None:
                if buffered >= bound:
                    flags |= 1
                if buffered < -bound:
                    flags |= 2
                buffered = None
            if buffered is None:
                buffered, offered = offered, None
        yield pins, view(ready), before


@dataclass(frozen=True)
class Case:
    name: str
    params: dict
    graph: dict
    bits: int
    design: SimpleNamespace
    short: int

    @property
    def path(self):
        return EXAMPLES / (self.name + ".xdl")

    @property
    def key(self):
        return self.name + "".join(f"_{k}{v}" for k, v in self.params.items())

    @property
    def sources(self):
        modules = {self.path}
        for name in self.graph.keys() - {self.name}:
            modules.add(MODULES[name.split("$W$")[0]])
        return modules

    @property
    def declarations(self):
        files = {TRIAL}
        if self.name in ("AlarmPanel", "AudioMeter"):
            files.add(EXAMPLES / "alerts.xdl")
        if self.name == "AudioMeter":
            files.add(EXAMPLES / "samples.xdl")
        return files


def panel(w):
    kind = f"Alerts$$Channel$W${w}"
    graph = {"AlarmPanel": {"supply": kind, "heat": kind}, **alert_graph(w)}
    ports = SimpleNamespace(SOURCES=[ROOT / EXAMPLES / "AlarmPanel.xdl"],
                            INPUTS=dict(rst=1, power=w, ack_power=w, thermal=w, ack_thermal=w),
                            OUTPUTS=dict(power_pending=w, thermal_pending=w))
    return Case("AlarmPanel", dict(W=w), graph, 2*w, interface(ports, list(alarm(w))), 8)


def alert_graph(w):
    merge, flags = f"Trial$$XMaskMerge$W${w}", f"Alerts$$Flags$W${w}"
    return {f"Alerts$$Channel$W${w}": dict(merge=merge, flags=flags), merge: {}, flags: {}}


def meter(w, n):
    params = f"$W${w}$N${n}"
    clip, limit = "Samples$$Clip" + params, "Trial$$XNarrow" + params
    audio_kind = "Samples$$Channel" + params
    slot = f"Trial$$XStored$W${n+1}"
    graph = {"AudioMeter": dict(audio=audio_kind, meter="Alerts$$Channel$W$2"),
             audio_kind: dict(clip=clip, slot=slot), clip: dict(limit=limit),
             slot: {}, limit: {}, **alert_graph(2)}
    ports = SimpleNamespace(SOURCES=[ROOT / EXAMPLES / "AudioMeter.xdl"],
                            INPUTS=dict(rst=1, valid_in=1, sample_in=w, ready_out=1, ack=2),
                            OUTPUTS=dict(ready_in=1, valid_out=1, sample_out=n, clipped=1, pending=2))
    return Case("AudioMeter", dict(W=w, N=n), graph, n+4, interface(ports, list(audio(w, n))), 10)


def widen():
    kind = "Trial$$XExtend$W$8$E$8"
    vectors = [(dict(sample_in=x), dict(sample_out=(x if x < 128 else x - 256) % 65536))
               for x in (0, 127, 128, 255)]
    design = SimpleNamespace(name="Widen", inputs=dict(sample_in=8), outputs=dict(sample_out=16),
                             domains={}, latch=None, vectors=vectors)
    return Case("Widen", {}, {"Widen": dict(ext=kind), kind: {}}, 0, design, 4)


def plans():
    yield widen(), False
    for default in (panel(4), meter(10, 8)):
        yield default, False
        yield default, True
    for other in (panel(1), panel(9), meter(9, 8), meter(17, 4)):
        yield other, False
