"""APB register reference, independent of the circuit and ROM data files."""

LEVELS = (1, 127, 128, 254)


def vectors(library, device):
    """Run a reset, one waited write per fault pair, four reads, and recovery."""
    result = []
    trim = 0

    def cycle(*, addr=0, data=0, phase="idle", stall=0, alarms=0, write=0, rst=0):
        nonlocal trim
        completed = phase == "access" and not stall
        blocked = alarms == 3 if device == 1 else alarms != 0

        def pins():
            adjusted = LEVELS[addr] + (trim if library == 1 else -trim)
            return dict(pready=1-stall, pslverr=int(completed and blocked),
                        prdata=adjusted % 256 if completed and not write and not blocked else 0,
                        offset=trim)

        row = dict(inputs=dict(rst=rst, psel=int(phase != "idle"), penable=int(phase == "access"),
                               pwrite=write, paddr=addr, pwdata=data, ready_in=1-stall,
                               too_hot=alarms >> 1, low_supply=alarms & 1))
        if result:
            row["before"] = pins()
        if rst:
            trim = 0
        elif completed and write and not blocked:
            trim = data
        result.append(dict(row, expect=pins()))

    def transfer(**values):
        cycle(phase="setup", **values)
        cycle(phase="access", stall=1, **values)
        cycle(phase="access", **values)

    cycle(rst=1)
    for flags, delta in enumerate([5, 255, 137, 12]):
        transfer(write=1, data=delta, alarms=flags)
        for addr in range(4):
            transfer(addr=addr)
        transfer(addr=1, alarms=flags)
        cycle()
    cycle(phase="setup", write=1, data=23)
    cycle(phase="access", write=1, data=23, rst=1)
    transfer(addr=3)
    return result
