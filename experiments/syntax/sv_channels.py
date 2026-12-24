"""Lower a checked channel to two local state machines with registered crossings."""


from typing import NamedTuple


class Timing(NamedTuple):
    edge: str
    trigger: str
    reset: str


def synchronize(name, value, timing, width=1):
    _, trigger, reset = timing
    bits = f"[{width-1}:0] " if width > 1 else ""
    return [
        f'    (* ASYNC_REG = "TRUE" *) reg {bits}{name}_meta, {name};',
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


def emit(name, ch, timing, expression):
    src, dst = timing[ch.source], timing[ch.destination]
    prefix = f"xdl${name}$cdc$"
    src_up, dst_up = prefix + "src_up", prefix + "dst_up"
    ready, valid = name + "$ready", name + "$valid"
    push, pop = prefix + "push", prefix + "pop"
    # Both clocks must complete local release before the first transfer.
    lines = synchronize(dst_up, "!" + dst.reset, src) + synchronize(src_up, "!" + src.reset, dst)
    lines += [
        f"    wire {push} = {ready} && {expression(ch.offer)};",
        f"    wire {pop} = {valid} && {expression(ch.accept)};",
    ]
    req, ack = prefix + "req", prefix + "ack"
    seen_req, seen_ack = prefix + "seen_req", prefix + "seen_ack"
    lines.append(f"    reg {req}, {ack};")
    lines.extend(synchronize(seen_req, req, dst))
    lines.extend(synchronize(seen_ack, ack, src))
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
