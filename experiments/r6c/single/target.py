"""A concrete endpoint policy, observed separately from command completion."""
from hashlib import sha256
import json

from ..bytespec import BASE, SIZE
from ..bytespec.cases import IMAGE
from ..bytespec.effects import Stop, check


def observe(rows):
    """Accept W before AW. Apply each word as soon as both halves are present."""
    ram = bytearray(IMAGE)
    events = []
    burst = reads = accepted = 0
    after_b_error = retained = dropped = 0
    active = address = cursor = None
    pending = []
    for n, (inp, post, pre) in enumerate(rows, 1):
        stop = None
        if inp["rst"]:
            if active is None:
                continue
            stop = Stop("reset", burst, accepted)
            dropped += len(pending)
            retained += accepted-len(pending)
        elif not pre["busy"]:
            if post["busy"]:
                active = inp["src"], inp["dst"], inp["length"]
                before = bytes(ram)
                writes = []
                burst = reads = accepted = 0
                address = cursor = None
                pending.clear()
            continue
        else:
            if active is None:
                raise ValueError(f"sample {n}: missing copy command")
            if pre["arvalid"] and inp["arready"]:
                cursor = pre["araddr"]-BASE
            if pre["rready"] and inp["rvalid"]:
                if cursor is None:
                    raise ValueError(f"sample {n}: read response before address")
                if (not 0 <= cursor <= SIZE-4 or
                        int.from_bytes(ram[cursor:cursor+4], "little") != inp["rdata"]):
                    raise ValueError(f"sample {n}: read does not match memory at {BASE+cursor:#x}")
                cursor += 4
                reads += 1
                if post["error"]:
                    stop = Stop("read_error", burst, reads)
            if pre["awvalid"] and inp["awready"]:
                address = pre["awaddr"]
            if pre["wvalid"] and inp["wready"]:
                pending.append((pre["wdata"], pre["wstrb"]))
                accepted += 1
            if address is not None:
                for word, mask in pending:
                    if not BASE <= address <= BASE+SIZE-4:
                        raise ValueError(f"sample {n}: write outside memory at {address:#x}")
                    writes.append((address, word, mask))
                    events.append((n, address, word, mask))
                    for lane in range(4):
                        if mask >> lane & 1:
                            ram[address-BASE+lane] = word >> (8*lane) & 255
                    address += 4
                pending.clear()
            if pre["bready"] and inp["bvalid"]:
                if address is None or pending:
                    raise ValueError(f"sample {n}: response before physical write")
                if post["error"]:
                    stop = Stop("write_error", burst, accepted)
                    after_b_error += accepted
                burst += 1
                reads = accepted = 0
                address = cursor = None
            if not post["irq"]:
                continue
        check(before, *active, writes, bytes(ram), stop=stop)
        active = None

    if active is not None:
        raise ValueError("missing completion or reset")
    return dict(words=len(events), applied_bytes=sum(mask.bit_count() for _, _, _, mask in events),
                reset_unpaired=dropped, reset_applied=retained, failed_b_applied=after_b_error,
                writes_sha256=sha256(json.dumps(events, separators=(",", ":")).encode()).hexdigest(),
                image_sha256=sha256(ram).hexdigest())
