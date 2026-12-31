"""Lower a checked channel to two local state machines with registered crossings."""

from typing import NamedTuple


class Timing(NamedTuple):
    edge: str
    trigger: str
    reset: str


def synchronize(name, value, timing, origin, width=1):
    _, trigger, reset = timing
    bits = f"[{width-1}:0] " if width > 1 else ""
    return [
        f'    (* ASYNC_REG = "TRUE" *) reg {bits}{name}_meta, {name};' + origin,
        f"    always @({trigger}) begin",
        f"        if ({reset}) begin",
        f"            {name}_meta <= 0;",
        f"            {name} <= 0;",
        "        end else begin",
        f"            {name}_meta <= {value};",
        f"            {name} <= {name}_meta;",
        "        end",
        "    end",
    ]


def emit(name, ch, timing, expression, *, mark):
    src, dst = timing[ch.source], timing[ch.destination]
    prefix = f"xumi${name}$cdc$"
    src_up, dst_up = prefix + "src_up", prefix + "dst_up"
    ready, valid = name + "$ready", name + "$valid"
    push, pop = prefix + "push", prefix + "pop"
    # Protocol internals originate at the channel declaration. The handshake
    # and payload expressions instead refer to their respective endpoints.
    origin = mark(ch.at)
    # Both clocks must complete local release before the first transfer.
    lines = synchronize(dst_up, "!" + dst.reset, src, origin)
    lines.extend(synchronize(src_up, "!" + src.reset, dst, origin))
    lines += [
        f"    wire {push} = {ready} && {expression(ch.offer)};" + mark(ch.offer.at),
        f"    wire {pop} = {valid} && {expression(ch.accept)};" + mark(ch.accept.at),
    ]
    if ch.mode == "async_fifo":
        lines.extend(fifo(name, prefix, ch, src, dst, expression, mark))
        return lines
    req, ack = prefix + "req", prefix + "ack"
    seen_req, seen_ack = prefix + "seen_req", prefix + "seen_ack"
    lines.append(f"    reg {req}, {ack};" + origin)
    lines.extend(synchronize(seen_req, req, dst, origin))
    lines.extend(synchronize(seen_ack, ack, src, origin))
    lines += [
        f"    assign {ready} = !{src.reset} && {dst_up} && ({req} == {seen_ack});",
        f"    assign {valid} = !{dst.reset} && {src_up} && ({seen_req} != {ack});",
        f"    always @({src.trigger}) begin",
        f"        if ({src.reset}) {req} <= 0;",
        f"        else if ({push}) {req} <= !{req};",
        "    end",
        f"    always @({dst.trigger}) begin",
        f"        if ({dst.reset}) {ack} <= 0;",
        f"        else if ({pop}) {ack} <= {seen_req};",
        "    end",
    ]
    return lines


def pointer(base, bits, advance, timing, origin):
    # Gray is registered next to its binary counterpart. Never cross the
    # combinational XOR or re-encode a sampled binary bus in the peer domain.
    return [
        f"    reg [{bits-1}:0] {base}, {base}_gray;" + origin,
        f"    wire [{bits-1}:0] {base}_next = {base} + 1'b1;",
        f"    always @({timing.trigger}) begin",
        f"        if ({timing.reset}) begin",
        f"            {base} <= 0;",
        f"            {base}_gray <= 0;",
        f"        end else if ({advance}) begin",
        f"            {base} <= {base}_next;",
        f"            {base}_gray <= {base}_next ^ ({base}_next >> 1);",
        "        end",
        "    end",
    ]


def fifo(name, prefix, ch, src, dst, expression, mark):
    origin = mark(ch.at)
    bits = ch.depth.bit_length()  # address + wrap bit
    w, r = prefix + "w", prefix + "r"
    seen_w, seen_r = prefix + "seen_w", prefix + "seen_r"
    mem = prefix + "words"
    # Pointers a full lap apart differ in the top two Gray bits, even for D=2.
    invert = 3 << (bits - 2)
    lines = pointer(w, bits, prefix + "push", src, origin)
    lines.extend(pointer(r, bits, prefix + "pop", dst, origin))
    lines.extend(synchronize(seen_r, r + "_gray", src, origin, bits))
    lines.extend(synchronize(seen_w, w + "_gray", dst, origin, bits))
    lines += [
        f"    assign {name}$ready = !{src.reset} && {prefix}dst_up && "
        f"({w}_gray != ({seen_r} ^ {bits}'d{invert}));",
        f"    assign {name}$valid = !{dst.reset} && {prefix}src_up && ({r}_gray != {seen_w});",
        f"    reg [{ch.width-1}:0] {mem} [0:{ch.depth-1}];" + origin,
        f"    always @({src.edge}) begin",
        f"        if ({prefix}push) {mem}[{w}[{bits-2}:0]] <= {expression(ch.payload)};"
        + mark(ch.payload.at),
        "    end",
        f"    assign {name}$data = {name}$valid ? {mem}[{r}[{bits-2}:0]] : {ch.width}'d0;",
    ]
    return lines
