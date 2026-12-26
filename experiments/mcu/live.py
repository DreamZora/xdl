"""Close the loop on observed DUT transfers, serial wires and watchdog pulses."""
from collections import deque
import json

from ..axi_lite.live import _finish, replay
from ..rv32.core.live import observe
from . import audit, i2c, spi, system, uart


def restart(rows):
    resets = [n for n, (pins, _, _) in enumerate(rows, 1) if pins["rst"]]
    pulses = [n for n, (_, after, _) in enumerate(rows, 1) if after["wd_reset"]]
    reasons = [n for n, (_, after, _) in enumerate(rows, 1) if after["wd_cause"]]
    armed = [n for n, (_, _, pre) in enumerate(rows, 1) if pre and pre["penable"]
             and pre["pwrite"] and pre["paddr"] == 0x1060 and pre["pwdata"] == 12]
    if (armed, pulses, reasons, resets) != ([463], [475], [475], [1, 476]):
        raise ValueError(f"watchdog timing: {armed}, {pulses}, {reasons}, {resets}")
    edge = resets[1]
    _, clean, busy = rows[edge-1]
    if (busy["gpio_out"] != 0x5a23 or not busy["wd_cause"] or clean["gpio_out"]
            or clean["pwm"] or not clean["tx"] or not clean["cs_n"] or clean["scl_low"]
            or clean["sda_low"] or clean["timer_irq"] or clean["uart_irq"]):
        raise ValueError("watchdog did not reset previously active outputs")
    if uart.decode(rows) != [0x41, 0x41]:
        raise ValueError("expected one byte in each boot")
    after = audit.audit("full", rows[edge-1:])
    return dict(armed=armed[0], pulse=pulses[0], reset=edge, restarts=1,
                exit_at=edge-1+after["exit_at"], after_reset=after)


def closed_loop(work, command, engine, rows, image):
    expected = b"\x01\0\0\0\x21\x03\0\0" + bytes(1016)
    return drive_board(work, command, engine, rows, image, 0x1000, expected, restart)


def drive_board(work, command, engine, rows, image, io_base, expected_ram, check):
    """Drive memory and serial inputs from accepted transfers, then check actual RAM."""
    def exchange(process, active):
        memory = system.Memory(image)
        actual, rx = [], deque()
        reset = True
        locations = {p: "Mcu."+p for p in rows[0][1]}
        for n, (expected, post, pre) in enumerate(rows, 1):
            if reset:
                peers = [spi.Peer(), i2c.Peer()]
                memory.reply = None
                rx.clear()
            # Only m1 traffic and the GPIO pattern come from the fixed schedule.
            pins = {k: v for k, v in expected.items() if k.startswith("m1_") or k == "gpio_in"}
            pins.update(memory.inputs(), rst=int(reset), rx=rx.popleft() if rx else 1)
            for peer in peers:
                pins.update(peer.inputs())
            if pins != expected:
                raise ValueError(f"sample {n}: reactive input differs from reference")
            process.stdin.write(json.dumps(dict(inputs=pins)) + "\n")
            process.stdin.flush()
            record = observe(process.stdout.readline(), n, pre if n > 1 else None,
                             post, active, locations)
            before, after = record["before"], record["after"]
            actual.append((pins, after, before))
            if not reset:
                memory.step(before)
                for peer in peers:
                    peer.step(after)
                if before["penable"] and before["pwrite"] and before["paddr"] == io_base:
                    rx.extend([1]*16 + uart.frame(0x5a))
            reset = bool(after["wd_reset"])
        _finish(process, active, len(rows))
        if memory.ram != expected_ram:
            raise ValueError("live RAM or sentinel corrupted")
        return check(actual)

    return replay(work, command, engine, exchange)
