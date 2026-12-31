"""Challenge the physical netlist with a unilateral reset after the link drains."""
from hashlib import sha256
import json

from xumi_tools.coverage import decode, require
from xumi_tools.replay.runner import replay
from ..stage64flow.reset import stimulus


def expected(edge, count, side, phantom):
    """The stimulus has one acceptance every ten edges. Each transfer takes four more."""
    if edge < 0:
        return dict(ready=None, queued=None, pending=None, sent=None, received=None)
    if edge <= 10*count:
        offers = range(1, 10*count+1, 10)
        return dict(ready=1, queued=int(edge in offers), pending=int(edge-3 in offers),
                    sent=sum(edge >= offer for offer in offers),
                    received=sum(edge >= offer+4 for offer in offers))
    since = edge - (10*count+1)
    return dict(ready=1, queued=0, sent=count if side == "rx" else 0,
                pending=int(phantom and since == 2),
                received=(count if side == "tx" else 0) + int(phantom and since >= 3))


def probes(work, inputs):
    work.mkdir()
    base = decode(inputs["contract_path"].read_bytes())
    cases = {}
    for count in (1, 2):
        for side in ("both", "tx", "rx"):
            rows = list(stimulus(count, side))
            key = f"{side}-{count}"
            contract = work/f"{key}.json"
            contract.write_text(json.dumps(dict(base, events=len(rows))))
            arguments = dict(inputs, contract_path=contract)

            def trial(phantom):
                vectors = work/(key+("-phantom" if phantom else "")+".jsonl")
                # The first common rising edge is edge zero. Each slot is 0, 1, 0.
                with vectors.open("x") as stream:
                    for n, row in enumerate(rows, 1):
                        level = int(n % 3 == 2)
                        require(row["tx_clk"] == row["rx_clk"] == level, "unexpected reset probe clocks")
                        outputs = expected((n+1)//3-1, count, side, phantom)
                        print(json.dumps(dict(inputs=row, expect=outputs)), file=stream)
                result = replay(**dict(arguments, vectors=vectors))
                require(result["checked"] == len(rows) and result["pins"]["status"] == "passed",
                        "incomplete physical reset probe")
                return result

            clean = trial(False)
            raw = "".join(json.dumps(dict(inputs=i))+"\n" for i in rows).encode()
            case = dict(events=len(rows), first=clean["first"], mismatches=clean["mismatches"],
                        sha256=sha256(raw).hexdigest(), phantom_delivery=None)
            if side != "both" and count == 1:
                require(clean["first"] == dict(event=41, port="pending", expected="0", actual="1")
                        and clean["mismatches"] == 26, "unexpected unilateral reset behavior")
                # Require the exact phantom pulse and increment, not just a first difference.
                require(trial(True)["status"] == "passed", "unexpected delivery after reset")
                case["phantom_delivery"] = 44
            else:
                require(clean["status"] == "passed", "unexpected transfer after drained reset")
            cases[key+".jsonl"] = case
    return cases
