"""Optional ORC experiment. Only consume checked graphs from the Rust binary."""

import ctypes as c

from .lljit import Kernel
from .lower import Emitter, interface, require


class Model:
    def __init__(self, graph):
        inputs, registers, outputs, reset = interface(graph)
        self._inputs, self._outputs, self._reset = inputs, outputs, reset
        self._offset = len(inputs) + len(registers)
        # Each I/O or register slot occupies two little-endian u64 words.
        self._words = (c.c_uint64 * (2 * (self._offset + 2 * len(outputs))))()
        self._kernel = Kernel(Emitter(graph).lower(inputs, registers, outputs, reset))
        self.restart()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self._kernel.close()

    def restart(self):
        # A mandatory first reset overwrites every register before observation.
        self._first = True

    def _read(self, start):
        words = self._words
        return {name: words[i*2] | (words[i*2+1] << 64)
                for i, name in enumerate(self._outputs, start)}

    def step(self, inputs):
        require(inputs.keys() == self._inputs.keys(), "input names differ from IR")
        for i, (name, bits) in enumerate(self._inputs.items()):
            value = inputs[name]
            require(type(value) is int and 0 <= value < 1 << bits, f"bad input {name}")
            self._words[2*i], self._words[2*i+1] = value, value >> 64
        if self._reset is not None and self._first:
            require(inputs[self._reset], "first step must assert reset")
        self._kernel.run(self._words)
        before = None
        offset = self._offset
        if self._reset is not None:
            if not self._first:
                before = self._read(offset)
            offset += len(self._outputs)
        self._first = False
        return before, self._read(offset)


def compile_ir(graph):
    """Create a model for 'with compile_ir(...) as model'. Explicit close also works."""
    return Model(graph)
