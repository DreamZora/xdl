"""Physical field decoding and an independent edge/priority oracle."""
import json
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run

REVISION = "82d32371ccb1cbf5413bc7e1ceba75e3b120ebdd256c134e185419b5020ebbd4"


def design(mask):
    edge = "falling" if mask & 1 else "rising"
    mode = "async" if mask & 2 else "sync"
    level = "low" if mask & 4 else "high"
    enabled = "!en" if mask & 8 else "en"
    return f"""module clock_pair(in clk: clock, in rst: reset, in en: bit @ctr,
                  in data: uint[2] @ctr, out q: uint[2] @ctr) {{
    domain ctr = {edge}(clk) reset {mode} {level}(rst)
    sync ctr {{
        reg held: uint[2] = {mask >> 4}
        next held = {enabled} ? data : held
        drive q = held
    }}
}}
"""


def vectors(mask):
    # Express the reference in terms of active and inactive levels. The
    # physical-field decoder and this logical caller do not share state.
    initial = (mask >> 4) & 3
    idle = mask & 1
    edge = idle ^ 1
    release = int(bool(mask & 4))
    stop = int(bool(mask & 8))
    # tuple = clock, active reset, enabled, word, expected
    wait = initial if mask & 2 else initial ^ 3
    rows = [
        (idle, True, False, 2, None),
        (edge, True, False, 2, initial),
        (idle, False, True, initial ^ 1, initial),
        (edge, False, True, initial ^ 3, initial ^ 3),
        (idle, False, False, initial, initial ^ 3),
        (edge, False, False, initial, initial ^ 3),
        (edge, True, True, initial ^ 2, wait),
        (edge, False, True, initial ^ 1, wait),
        (idle, False, True, initial ^ 3, wait),
        (edge, False, True, initial ^ 1, initial ^ 1),
        (idle, True, False, initial ^ 1, initial if mask & 2 else initial ^ 1),
        (edge, True, True, initial ^ 2, initial),
    ]
    events = []
    for clk, reset, enable, data, q in rows:
        row = dict(inputs=dict(clk=clk, rst=release ^ int(reset), en=stop ^ int(enable), data=data))
        if q is not None:
            row["expect"] = dict(q=q)
        events.append(json.dumps(row)+"\n")
    return "".join(events)


def inspect(args, out):
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "wrong revision")
    exe = (args.kit/"xumi").resolve(strict=True)
    tool = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/tmp"]
    trail = json.loads((out/"queries.json").read_text())
    active = {}
    for i, item in enumerate(trail):
        mask = item["mask"]
        image = (args.test/item["site"]/str(mask)/"td/design.bit").resolve(strict=True)
        part = out/f"{i}.toml"
        selectors = [value for address, _ in item["fields"] for value in ("--bit",str(address))]
        def query(binary, label):
            return run([*tool, "--ro-bind", binary, "/image.bit", "--ro-bind", part, "/part/device.toml",
                        "/xumi","device","inspect","/part","--image","/image.bit",*selectors],
                       out/f"{i}-{label}.log")
        if i == 0:
            bad = query(out/"broken.bit", "bad")
            require(bad.returncode == 1 and "E_DEVICE_INSPECT" in bad.stderr and not bad.stdout,
                    "corrupted final CRC")
        valid = query(image, "read")
        require(valid.returncode == 0, f"native readback {i}")
        receipt = json.loads(valid.stdout)
        checks = receipt["matches"]
        require(receipt["image"]["packets"] == 1280 and len(checks)==6, "image coverage")
        decoded = 0
        for pos, (entry, (at, level)) in enumerate(zip(checks,item["fields"],strict=True)):
            require(entry["sent"] and entry["bit"] == at and type(entry["value"]) is bool, "unsent")
            decoded |= (entry["value"] ^ level) << pos
        require(decoded == mask % 64, f"wrong control {i}")
        active[mask % 64] = decoded
    controls = {}
    for expected, observed in sorted(active.items()):
        inputs = out/f"{expected}.jsonl"
        save_report(inputs,vectors(expected))
        def simulate(mask, tag):
            model = out/f"{expected}-{tag}.xum"
            save_report(model,design(mask))
            return run([*tool, "--ro-bind", model, "/clock_pair.xum", "--ro-bind", inputs, "/vector.jsonl",
                        "/xumi","/clock_pair.xum","--events","/vector.jsonl"], out/f"{expected}-{tag}.log")
        mutants = []
        if expected == 0:
            for i in range(6):
                bad = simulate(observed ^ (1 << i), str(i))
                require(bad.returncode == 1 and "mismatch" in bad.stderr.lower(), f"mutation {i}")
                mutants.append(i)
        correct = simulate(observed, "good")
        require(correct.returncode == 0, f"event replay {expected}")
        summary = json.loads(correct.stdout.splitlines()[-1])
        require(summary == dict(checked=11, events=12, status="ok", engine="interpreter"), "trace")
        controls[expected] = dict(**summary, rejected=mutants)
    return dict(revision=REVISION, files=len(trail), controls=controls, final_crc_restored=True)
