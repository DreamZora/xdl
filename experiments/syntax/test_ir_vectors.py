"""Test-only two-state consumer of the IR, independent of RTL emission."""

import operator
import unittest

from .frontend import compile_source
from .suite import VARIANTS, cases
from ..example_history import ROOT


BINARY = {
    "+%": operator.add, "-%": operator.sub, "+&": operator.add,
    "&": operator.and_, "|": operator.or_, "^": operator.xor,
    "==": operator.eq, "!=": operator.ne, "<": operator.lt,
    "<=": operator.le, ">": operator.gt, ">=": operator.ge,
}


def evaluate(expr, env):
    op = expr.op
    if op == "ref":
        return env[expr.value]
    if op == "const":
        return expr.value
    args = [evaluate(arg, env) for arg in expr.args]
    if op == "!":
        return int(not args[0])
    if op == "mux":
        return args[1] if args[0] else args[2]
    if op == "cat":
        return (args[0] << expr.args[1].width) | args[1]
    mask = (1 << expr.width) - 1
    if op in ("slice", "bit_at"):
        return (args[0] >> expr.value) & mask
    return BINARY[op](*args) & mask


def settle(design, inputs, state):
    env = inputs | state
    for name, expr in design.wires.items():
        env[name] = evaluate(expr, env)
    return env


def read_all(expressions, env):
    return {name: evaluate(expr, env) for name, expr in expressions.items()}


class IRVectorTests(unittest.TestCase):
    def check_vectors(self, design, vectors):
        if design.memories or design.instances:
            raise ValueError("use an RTL testbench for memories or instances")
        domain = next(iter(design.domains.values()), None)
        if design.latch or len(design.domains) > 1:
            raise ValueError("requires an event-level testbench")
        ports = set(design.inputs)
        if domain:
            if domain.edge not in ("rising", "falling") or not domain.reset or domain.async_sync:
                raise ValueError("requires an event-level testbench")
            ports.remove(domain.clock)
        state = {}
        for index, (inputs, expected, *before) in enumerate(vectors, 1):
            context = f"sample {index}, inputs={inputs}"
            self.assertEqual(inputs.keys(), ports, context)
            for name, value in inputs.items():
                kind = design.inputs[name]
                width = kind if isinstance(kind, int) else 1
                if type(value) is not int or not 0 <= value < (1 << width):
                    raise ValueError(f"{context}: invalid two-state input {name}")
            if domain:
                reset = inputs[domain.reset] == domain.active_high
                if index == 1 and not reset:
                    raise ValueError("unknown state before the first reset")
                # At the first reset edge there is no defined pre-edge state.
                old = settle(design, inputs, state) if index > 1 else {}
                if index > 1 and before:
                    self.assertEqual(read_all(design.drives, old), before[0],
                                     f"before {context}")
                # Every register reads the same pre-edge environment.
                state = read_all(design.initial, {}) if reset else read_all(design.updates, old)
            env = settle(design, inputs, state)
            self.assertEqual(read_all(design.drives, env), expected, f"after {context}")

    def test_scope(self):
        for mode in ("both", "low", "phases", "level"):
            src = ROOT / "examples" / "clocks" / f"{mode}.xdl"
            with self.assertRaisesRegex(ValueError, "event-level"):
                self.check_vectors(compile_source(src.read_text()), [])
        blink = compile_source((ROOT / "examples/blink/next.xdl").read_text())
        for rst, error in ((0, "unknown state"), ("X", "two-state")):
            with self.assertRaisesRegex(ValueError, error):
                self.check_vectors(blink, [({"rst": rst}, {"led": 0})])

    def test_independent_vectors(self):
        configurations = samples = 0
        for circuit, params, vectors in cases():
            for variant in VARIANTS:
                with self.subTest(circuit=circuit, params=params, variant=variant):
                    path = ROOT / "examples" / circuit / f"{variant}.xdl"
                    design = compile_source(path.read_text(), params)
                    self.assertEqual(design.variant, variant)
                    self.check_vectors(design, vectors)
                    configurations += 1
                    samples += len(vectors)
        self.assertEqual((configurations, samples), (108, 11238))
