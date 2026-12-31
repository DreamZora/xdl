"""Load a two-state event simulator compiled directly from Xumi's hardware IR."""

from array import array
from ctypes import CDLL, POINTER, c_size_t, c_uint64
from dataclasses import dataclass
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .ir import width
from .native_c import emit, layout


def cycle_events(design, vectors):
    """Convert the shared suite's cycle samples to complete input snapshots."""
    if design.latch or len(design.domains) > 1:
        raise ValueError("use explicit events for latches or multiple clocks")
    domain = next(iter(design.domains.values()), None)
    if domain and (domain.edge == "both" or domain.async_sync or not domain.reset):
        raise ValueError("use explicit events for this domain")
    events = []
    for i, (pins, expected, *before) in enumerate(vectors):
        if expected is None or len(before) > 1 or (before and not domain):
            raise ValueError(f"sample {i+1}: invalid cycle expectations")
        if not domain:
            events.append((pins, expected))
            continue
        if domain.clock in pins:
            raise ValueError("clock is implicit in cycle vectors")
        idle = int(domain.edge == "falling")
        stable = pins | {domain.clock: idle}
        events.append((stable, before[0] if i and before else None))
        events.append((pins | {domain.clock: 1 - idle}, expected))
        events.append((stable, None))
    return events


def pack(values, ports, limbs, index):
    if values.keys() != ports.keys():
        raise ValueError(f"event {index}: expected ports {list(ports)}, got {list(values)}")
    for name, kind in ports.items():
        value = values[name]
        if type(value) is not int or value < 0 or value.bit_length() > width(kind):
            raise ValueError(f"event {index}: invalid two-state value for {name}: {value!r}")
    return [(values[name] >> shift) & ((1 << 64) - 1) for name, shift, _ in limbs]


def unpack(words, layout, start=0):
    values = {}
    for name, shift, offset in layout:
        values[name] = values.get(name, 0) | (words[start + offset] << shift)
    return values


@dataclass(frozen=True)
class _Batch:
    owner: object
    words: array
    length: int
    checked: int
    unknown_prefix: int


class Native:
    """Compile once. A batch always starts from a fresh hardware state."""

    def __init__(self, design):
        source = emit(design)
        self.design = design
        self.inputs = tuple(layout(design.inputs))
        self.outputs = tuple(layout(design.outputs))
        self.stride = 1 + len(self.inputs) + len(self.outputs)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "model.so"
            result = subprocess.run(
                ["clang", "-std=c23", "-O2", "-shared", "-fPIC", "-x", "c", "-", "-o", path],
                input=source, capture_output=True, text=True, timeout=30)
            if result.returncode:
                raise RuntimeError(f"clang exited with {result.returncode}: {result.stderr}")
            self._simulate = CDLL(str(path)).simulate
        ptr = POINTER(c_uint64)
        self._simulate.argtypes = [ptr, c_size_t, c_size_t, ptr, ptr]
        self._simulate.restype = c_size_t

    def prepare(self, events):
        """Check complete pins and reset coverage before entering native code."""
        words = array("Q")
        checked = unknown = 0
        d = self.design
        pending = set(d.domains)
        closed = bool(d.latch)
        previous = None
        for i, (pins, expected) in enumerate(events, 1):
            encoded = pack(pins, d.inputs, self.inputs, i)
            if pending:
                initialized = set()
                for name, domain in d.domains.items():
                    clock = domain.clock
                    edge = (previous is not None and pins[clock] != previous[clock]
                            and (domain.edge == "both" or pins[clock] == (domain.edge == "rising")))
                    reset = pins[domain.reset] == domain.active_high
                    if reset and (domain.async_sync or edge):
                        initialized.add(name)
                    elif edge:
                        raise ValueError(f"event {i}: reset all domains before sampling {name}")
                pending.difference_update(initialized)
                previous = pins.copy()
            if closed and pins[d.latch.gate] == d.latch.high:
                closed = False
            if pending or closed:
                unknown = i
                if expected is not None:
                    raise ValueError(f"event {i}: cannot check unknown state before reset or latch opens")
            words.append(int(expected is not None))
            words.extend(encoded)
            if expected is None:
                words.extend([0] * len(self.outputs))
            else:
                words.extend(pack(expected, d.outputs, self.outputs, i))
                checked += 1
        if not words:
            raise ValueError("empty event batch")
        return _Batch(self, words, len(words) // self.stride, checked, unknown)

    def _execute(self, batch, repeats, trace):
        if batch.owner is not self or len(batch.words) != self.stride * batch.length:
            raise ValueError("invalid batch or model mismatch")
        if type(repeats) is not int or repeats <= 0 or c_size_t(repeats).value != repeats:
            raise ValueError("expected a positive repeat count fitting size_t")
        words = (c_uint64 * len(batch.words)).from_buffer(batch.words)
        actual = (c_uint64 * len(self.outputs))()
        event = self._simulate(words, batch.length, repeats, actual, trace)
        if event:
            row = self.stride * (event - 1)
            inputs = unpack(words, self.inputs, row + 1)
            expected = unpack(words, self.outputs, row + self.stride - len(self.outputs))
            results = unpack(actual, self.outputs)
            name = next(n for n in results if results[n] != expected[n])
            raise AssertionError(f"event {event}: {name}={results[name]} expected={expected[name]} "
                                 f"inputs={inputs}")

    def check(self, batch, repeats=1):
        if not batch.checked:
            raise ValueError("no observations in this batch")
        self._execute(batch, repeats, None)

    def run(self, events):
        """Return output dictionaries, with None for the uninitialized prefix."""
        batch = self.prepare(events)
        trace = (c_uint64 * (batch.length * len(self.outputs)))()
        self._execute(batch, 1, trace)
        return [None if i < batch.unknown_prefix else unpack(trace, self.outputs, i * len(self.outputs))
                for i in range(batch.length)]
