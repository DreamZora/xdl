"""Compare persistent and clean builds across real storage choices and failures."""
import json

from experiments.conv.edits.session import session
from experiments.interconnect.edits import normalized
from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage7d.check_session import request
from experiments.stage8b.simulation.trace import compare, stimuli
from experiments.stage93.increment.replay import ALL

from .oracle import vectors


def switches(work, exe, family):
    record = {}
    path = work / "lib" / family / "read_copy.xum"
    original = path.read_text()
    with session(work, exe, errors=True) as hot:
        def pair(label, *, readers=2, width=8, depth=4, policy=1, roots=("lib",), error=None):
            params = dict(R=readers, W=width, D=depth, POLICY=policy)
            msg = dict(version=1, top="bank.xum", library_roots=list(roots), params=params, emit=ALL)
            if error is None:
                rows, _ = vectors(readers, width, depth, policy)
                (work / "events").write_text(stimuli(rows))
                msg["events"] = "events"
            with session(work, exe, errors=bool(error)) as cold:
                want = request(cold, msg)
            result = request(hot, msg)
            require(normalized(want) == normalized(result), label)
            if error:
                diag = result["diagnostic"]
                require(not result["ok"] and diag["code"] == error
                        and "trace" not in result and "artifacts" not in result, diag)
                record[label] = dict(error=error, line=diag["primary"]["line"],
                                     column=diag["primary"]["column"])
                return
            require(result["ok"] and set(result["artifacts"]) == set(ALL), result.keys())
            notices = [n["code"] for n in result.get("notices", [])]
            require(notices == (["N_UNVERIFIED_PARAMS"] if width == 9 else []), notices)
            output = "\n".join(map(json.dumps, result["trace"]))
            diff = compare(rows, dict(q=readers*width), output, detailed=False)
            require(diff is None, (label, diff))
            record[label] = dict(rebuilt=len(result["rebuilt"]), reused=len(result["reused"]),
                                 notices=notices, events=2*len(rows))
            return result["artifacts"]

        first = pair("old")
        require(pair("steady") == first and not record["steady"]["rebuilt"], "no reuse")
        new = pair("new", policy=2)
        require(new["ir"] != first["ir"] and record["new"]["reused"] == 1, "expected one shared copy")
        pair("invalid_policy", policy=3, error="E_CONSTRAINT")
        pair("zero_ports", readers=0, error="E_PARAM")
        pair("missing", roots=(), error="E_IMPORT")
        pair("untested", width=9)
        pair("resize", readers=3, depth=7, width=5)
        path.write_text(edit(original, "write words(waddr, wdata, we, mask)",
                             "write words(waddr, wdata, we, mask)\n"
                             "        write words(waddr, wdata, we, mask)"))
        pair("two_writes", error="E_RAM")
        path.write_text(original)
        require(pair("restored") == first, "changed artifacts after restore")
    return record
