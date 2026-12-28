"""Run the 53io matrix through the relocated extension, comparing CLI reports bytewise."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ..stage33b.__main__ import digest
from ..stage36a.audit import elaborated
from ..stage39b.shared import require
from ..stage52ram import CASES
from ..stage53io import LEGACY, NATIVE
from . import HERE, execute


def io_cases(args, root):
    ref = HERE.parent/"stage53io"/"results.json"
    require((args.io/"results.json").read_bytes() == ref.read_bytes(), "stale 53io archive")
    baseline = json.loads(ref.read_bytes())
    hx = json.loads((HERE.parent/"stage39b"/"results.json").read_bytes())
    require(digest(args.model) == baseline["model"], "changed model")

    def design(item):
        d, _, key = item
        netlist = args.build/key
        original = baseline["cases"][key]
        require(digest(netlist/"routed.v") == original["routed"] and
                digest(netlist/"bench.sv") == original["bench"], "wrong post-route netlist or bench")
        records = {}
        for kind in ("base", "extra", "fault"):
            prior = args.io/key/kind
            expected = original[kind]
            require(digest(prior/"stimulus.txt") == expected["inputs"] and
                    digest(prior/"expected.log") == expected["expected"], "wrong input or oracle")
            for mode in ([NATIVE] if kind == "fault" else [NATIVE, LEGACY]):
                target = Path(key)/kind/mode
                result = execute(root, "ice40.io:replay", "--mode", mode, "--model", args.model,
                                 "--netlist", netlist/"routed.v", "--bench", netlist/"bench.sv",
                                 "--input", prior/"stimulus.txt", "--expected", prior/"expected.log",
                                 "--out", target, code=int(kind == "fault" or mode == LEGACY))
                path = root/target
                require((path/"results.json").read_bytes() == (prior/mode/"results.json").read_bytes()
                        and result == json.loads((path/"results.json").read_bytes()), "CLI drift")
                require(all(result[n] == expected[mode][n] for n in ("trace", "first_error", "status"))
                        and digest(path/"run.log") == expected[mode]["trace"], "wrong trace")
                active = dict(hx["cases"][key]["physical"], SB_RAM40_4K=d//256)
                require(elaborated(path/"run.vvp") == active, "wrong active cell inventory")
                records[kind+"/"+mode] = digest(path/"results.json")
        print(key, "matched original tool reports", len(records), flush=True)
        return key, records

    with ThreadPoolExecutor(args.jobs) as pool:
        return dict(pool.map(design, CASES))
