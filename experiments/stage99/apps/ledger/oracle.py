"""Build APB vectors from packet receipts, independent of the hardware counters."""

import json


def vectors(library: int, device: int) -> list[dict]:
    block = {1: 1, 2: 4}[library]
    reject_single = {1: False, 2: True}[device]
    receipts = []
    rows = []

    def totals():
        blocks = sum((length + block - 1) // block for length in receipts)
        return {"billed_bytes": blocks * block % (1 << 32), "packets": len(receipts)}

    def transfer(addr, size=None, *, waits=0, crc_bad=0, length_bad=0,
                 error=False, cancel=False):
        request = dict(psel=1, pwrite=int(size is not None), paddr=addr,
                       pwdata=size or 0, crc_bad=crc_bad, length_bad=length_bad)

        def sample(enable, ready, *, reset=0, fault=0, read=0, post=None):
            inputs = dict(request, penable=enable, ready_in=ready, rst=reset)
            bus = dict(pready=ready, pslverr=fault, prdata=read)
            before = bus | totals()
            if reset:
                receipts.clear()
            elif post is not None:
                receipts.append(post)
            rows.append(dict(inputs=inputs, before=before, expect=bus | totals()))

        sample(0, 1)
        for _ in range(waits):
            sample(1, 0)
        if cancel:
            sample(1, 1, reset=1)
        elif error:
            sample(1, 1, fault=1)
        elif size is not None:
            sample(1, 1, post=size)
        else:
            sample(1, 1, read=totals()[{0: "billed_bytes", 4: "packets"}[addr]])

    idle = dict(psel=0, penable=0, pwrite=0, paddr=0, pwdata=0,
                ready_in=1, crc_bad=0, length_bad=0)
    quiet = dict(pready=1, pslverr=0, prdata=0)
    rows.append(dict(inputs=idle | {"rst": 1}, expect=quiet | totals()))
    transfer(0, 3, waits=2)
    transfer(0, 5, crc_bad=1, error=reject_single)
    transfer(0, waits=1, crc_bad=1, length_bad=1)
    transfer(4)

    transfer(0, 6, length_bad=1, error=reject_single, waits=1)
    transfer(0, 7, crc_bad=1, length_bad=1, waits=2, error=True)
    transfer(0, 0, error=True)
    transfer(4, 1, error=True)
    transfer(1, error=True)
    transfer(0, 4)
    transfer(0, 0xFFFFFFFF)
    transfer(0)
    transfer(4)

    transfer(0, 9, waits=1, cancel=True)
    transfer(0)
    transfer(4)
    transfer(0, 11)
    transfer(0, 2, length_bad=1, error=reject_single)
    transfer(0)
    transfer(4)
    rows.append(dict(inputs=idle | {"rst": 0}, before=quiet | totals(), expect=quiet | totals()))
    return rows


if __name__ == "__main__":
    for row in vectors(1, 1):
        print(json.dumps(row, separators=(",", ":")))
