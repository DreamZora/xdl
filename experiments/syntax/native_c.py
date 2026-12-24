"""Emit one C23 batch evaluator for a verified, two-state hardware graph."""

from itertools import chain

from .ir import nodes, width
from .verify_ir import verify


def layout(ports):
    """Flatten each unsigned value to low-to-high 64-bit limbs."""
    offset = 0
    for name, kind in ports.items():
        for shift in range(0, width(kind), 64):
            yield name, shift, offset
            offset += 1


def ctype(bits):
    return f"unsigned _BitInt({bits})"


def operation(node, env, ids):
    op = node.op
    if op == "const":
        return f"0x{node.value:x}uwb"
    if op == "ref":
        return env[node.value]
    args = [ids[arg] for arg in node.args]
    a = args[0]
    if op == "!":
        return f"!{a}"
    if op == "mux":
        return f"{a} ? {args[1]} : {args[2]}"
    if op in ("slice", "bit_at"):
        return f"{a} >> {node.value}"
    b = args[1]
    if op == "cat":
        return f"(({ctype(node.width)}){a} << {node.args[1].width}) | {b}"
    if op == "+&":
        return f"({ctype(node.width)}){a} + {b}"
    if op in ("+%", "-%", "&", "|", "^", "==", "!=", "<", "<=", ">", ">="):
        return f"{a} {op.removesuffix('%')} {b}"
    node.at.error("E_TARGET", f"unsupported native operation {op}")


def expressions(design, roots, env):
    # The order of wire bindings is significant. Re-evaluate after committing
    # storage so even an output behind a chain of wires sees the new state.
    order = list(nodes(chain(design.wires.values(), roots)))
    ids = {node: f"e{i}" for i, node in enumerate(order)}
    bindings = env | {name: ids[node] for name, node in design.wires.items()}
    lines = [f"{ctype(node.width)} {ids[node]} = {operation(node, bindings, ids)};"
             for node in order]
    return lines, ids


def advance(design, env, offsets):
    lines, ids = expressions(design, chain(design.initial.values(), design.updates.values()), env)
    assignments = []
    for i, (name, domain) in enumerate(design.domains.items()):
        clock = env[domain.clock]
        previous = f"row[{offsets[domain.clock]} - STRIDE]"
        trigger = {"rising": f"!{previous} && {clock}",
                   "falling": f"{previous} && !{clock}",
                   "both": f"{previous} != {clock}"}[domain.edge]
        lines.append(f"int edge{i} = n && ({trigger});")
        reset = ("!" if not domain.active_high else "") + env[domain.reset]
        local = f"({reset} || release{i})" if domain.async_sync else reset
        enable = f"({reset} || edge{i})" if domain.async_sync else f"edge{i}"
        for reg, update in design.updates.items():
            if design.owners[reg] == name:
                value = f"{local} ? {ids[design.initial[reg]]} : {ids[update]}"
                assignments.append(f"if ({enable}) {env[reg]} = {value};")
        if domain.async_sync:
            assignments.append(f"if ({reset}) release{i} = 2; "
                               f"else if (edge{i} && release{i}) --release{i};")
    return lines + assignments


def emit(design):
    """The batch ABI uses one compare flag, input limbs, then expected limbs per row."""
    verify(design)
    for collection, kind in ((design.instances, "instance"), (design.memories, "RAM"),
                             (design.channels, "channel")):
        if collection:
            next(iter(collection.values())).at.error("E_TARGET", f"native model does not support {kind}")
    for domain in design.domains.values():
        if not domain.reset:
            domain.at.error("E_TARGET", "native model requires defined reset state")
    for name, kind in (design.inputs | design.outputs | design.registers).items():
        if width(kind) > 4096:
            design.locations[name].error("E_TARGET", "native model supports at most 4096 bits")
    for node in design.nodes():
        if node.width > 4096:
            node.at.error("E_TARGET", "native model supports at most 4096 bits")

    inputs, outputs = list(layout(design.inputs)), list(layout(design.outputs))
    words = len(outputs)
    if not words:
        design.at.error("E_TARGET", "native model requires outputs")
    stride = 1 + len(inputs) + words
    env = {name: f"i{i}" for i, name in enumerate(design.inputs)}
    env.update((name, f"r{i}") for i, name in enumerate(design.registers))
    state = [f"{ctype(width(kind))} {env[name]} = 0;" for name, kind in design.registers.items()]
    state += [f"int release{i} = 0;" for i, domain in enumerate(design.domains.values())
              if domain.async_sync]
    state.append(f"uint64_t out[{words}] = {{0}};")
    body, offsets = [], {}
    for name, shift, offset in inputs:
        t = ctype(width(design.inputs[name]))
        if not shift:
            offsets[name] = offset + 1
            body.append(f"{t} {env[name]} = row[{offset+1}];")
        else:
            body.append(f"{env[name]} |= ({t})row[{offset+1}] << {shift};")
    if design.domains:
        body += ["{", *advance(design, env, offsets), "}"]
    if design.latch:
        body.append(f"if ({env[design.latch.gate]} == {int(design.latch.high)}) {{")
    lines, ids = expressions(design, design.drives.values(), env)
    body += lines
    body += [f"out[{offset}] = {ids[design.drives[name]]} >> {shift};"
             for name, shift, offset in outputs]
    if design.latch:
        body.append("}")
    state_text = "\n        ".join(state)
    body_text = "\n            ".join(body)
    return f"""#include <stdint.h>
#include <stddef.h>
enum {{ STRIDE = {stride}, OUTPUTS = {words} }};
size_t simulate(const volatile uint64_t *events, size_t length, size_t repeats,
                uint64_t *actual, uint64_t *trace) {{
    for (size_t rep = 0; rep < repeats; ++rep) {{
        {state_text}
        for (size_t n = 0; n < length; ++n) {{
            const volatile uint64_t *row = events + n * STRIDE;
            {body_text}
            for (size_t j = 0; j < OUTPUTS; ++j) {{
                if (trace) trace[n * OUTPUTS + j] = out[j];
                if (row[0] && row[STRIDE - OUTPUTS + j] != out[j]) {{
                    for (size_t k = 0; k < OUTPUTS; ++k) actual[k] = out[k];
                    return n + 1;
                }}
            }}
        }}
    }}
    return 0;
}}
"""
