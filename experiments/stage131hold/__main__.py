"""Replay the frozen partition migration and the two independent first drafts."""

from experiments.holdout import submitted
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage78lang import require
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, hardware, write_rows
from .oracle import calibrate, gauge, partition

HERE = Path(__file__).resolve().parent


def same(hot, cold):
    for key in ("ok", "trace", "diagnostic", "artifacts"):
        require(hot.get(key) == cold.get(key), (key, hot.get("diagnostic"), cold.get("diagnostic")))


def request(work, sources, rows):
    for src in sources:
        (work / src.name).write_bytes(src.read_bytes())
    write_rows(work, rows, "start.jsonl")
    return dict(version=1, top=sources[0].name, libs=[s.name for s in sources[1:]],
                emit=EMIT, sim="start.jsonl")


def replay(work, exe, req, reply, case, state):
    top = Path(req["top"]).stem
    require(reply["ok"], reply.get("diagnostic"))
    require(reply["trace"] == expected(case[2]), top)
    result, _ = hardware(work, exe, top, req, *case)
    for cost in result["costs"].values():
        require(cost["flops"] == state, (top, cost))
    return result


def isolated(work, exe, req, first, fault):
    run = isolated_run(work, exe)
    _, broken, (code, _, _) = fault
    path = work / req["top"]
    source = path.read_text()
    path.write_text(broken)
    run(path.name, "--lib", req["libs"][0], "--emit", "gates", error=code)
    path.write_text(source)
    line = run("--session-v1", data=(json.dumps(req) + "\n").encode())
    same(json.loads(line), first)


def inspect(reply, top, candidate, edited):
    """Check both names per pair, actual site assignments and per-instance state."""
    artifacts = reply["artifacts"]
    defs = artifacts["ir"]["definitions"]
    instances = defs[top]["instances"]
    paths = {k: v["definition"] for k, v in instances.items()}
    mapping = {f"{top}.{k}": v for k, v in paths.items()}
    require(artifacts["netmap"]["paths"] == {top: top, **mapping}, paths)
    require(set(defs) == {top, *paths.values()}, paths)
    sites = {}
    if top == "journal":
        for zone, command, ack in [(37, "Cmd", "Ack"), (51, "WideCmd", "WideAck"),
                                   (14, "Cmd", "Decision" if edited else "Ack")]:
            if candidate:
                sites[f"p{zone}"] = dict(A=command, B=ack)
            else:
                sites[f"a{zone}"] = dict(T=command)
                sites[f"b{zone}"] = dict(T=ack)
        for site, names in sites.items():
            unit = defs[paths[site]]
            params = unit["type_parameters"]
            require({k: v["name"] for k, v in params.items()} == names, (site, params))
            for key, value in params.items():
                field = dict(A="command", B="response", T="saved")[key]
                reg = unit["signals"][field]
                require(reg["role"] == "register" and reg["layout"] == value, (site, field))
                if value["name"] in ("Ack", "Decision"):
                    flag, = (f for f in value["fields"] if f["name"] == "fault")
                    require(flag["low"] == (0 if value["name"] == "Decision" else 2), flag)
    else:
        for i, width in enumerate((6, 8, 10) if edited else (6, 10, 6)):
            site = f"bank$gen${i}"
            sites[site] = dict(W=width)
            require(defs[paths[site]]["parameters"] == sites[site], paths)
    require(set(paths) == set(sites), paths)
    for a in sites:
        for b in sites:
            require((sites[a] == sites[b]) == (paths[a] == paths[b]), paths)
    state = sum(signal["width"] for key in paths.values() for signal in defs[key]["signals"].values()
                if signal["role"] == "register")
    require(state == (24 if top == "mirror" and edited else 22), state)
    return dict(definitions=len(defs), instances=sites, state_bits=state)


def replace(text, old, new):
    require(text.count(old) == 1, old)
    return text.replace(old, new)


def upgrade(text, top, candidate):
    if top == "journal":
        text = replace(text, "in r14: Ack", "in r14: Decision")
        text = replace(text, "    struct WideCmd",
                       "    struct Decision { tag: uint[2], fault: bit }\n    struct WideCmd")
        tag = "inst p14 = retain_pair[A = Cmd, B = " if candidate else "inst b14 = retain[T = "
        return replace(text, tag + "Ack", tag + "Decision")
    if candidate:
        return replace(replace(text, "14, width = 3", "14, width = 5"),
                       "51, width = 5", "51, width = 4")
    return replace(text, "[3, 5, 3]", "[3, 4, 5]")


def faults(source, top, candidate):
    # All mutations start from the original source.
    if top == "journal":
        pin = "reply = " if candidate else "d = "
        site = "journal.p14" if candidate else "journal.b14"
        yield "mixed", replace(source, pin + "r14", pin + "c14"), ("E_TYPE", site, "c14")
        yield "crossed", replace(source, pin + "r14", pin + "r37"), 65536
        if candidate:
            link = "inst p14 = retain_pair[A = Cmd, B = "
            for name, arg, token in (("category", "uint[3]", "struct"), ("width", "WideAck", "where")):
                yield name, replace(source, link + "Ack", link + arg), ("E_CONSTRAINT", site, token)
    elif candidate:
        yield "missing", replace(source, "id = 14", "id = 17"), ("E_RANGE", top, "14")
        yield "outside", replace(source, "$index(ROWS.id, 14)", "3"), ("E_RANGE", top, "3")
        order = [f"$index(ROWS.id, {i})" for i in (37, 51, 14)]
        yield "swapped", replace(source, ", ".join(order), ", ".join(reversed(order))), 0
    else:
        yield "missing", replace(source, "[37, 51, 14]", "[37, 51, 17]"), 0
        yield "outside", replace(source, "$at(IDS, i)", "$at(IDS, i + 1)"), ("E_RANGE", top, "+")
        yield "swapped", replace(source, "[37, 51, 14]", "[14, 51, 37]"), 0


def rejection(work, reply, text, wanted):
    require(not reply["ok"], "unnoticed fault")
    diag = reply["diagnostic"]
    if isinstance(wanted, int):
        event = dict(index=2, phase="after", signal="image", expected=589824, actual=wanted)
        require(diag["code"] == "E_MISMATCH" and event.items() <= diag["event"].items(), diag)
        return event
    at = diag["primary"]
    lines = text if at["file"] in ("journal.xum", "mirror.xum") else (work / at["file"]).read_text()
    token = lines.splitlines()[at["line"]-1][at["column"]-1:at["end_column"]-1]
    require(not reply.get("trace") and (diag["code"], diag["instance"], token) == wanted, diag)
    return dict(code=diag["code"], instance=diag["instance"], token=token, at=at)


def migration(work, exe, top, candidate):
    folder = HERE / ("migrated" if candidate else "original") / top
    files = [folder / (top + ".xum")]
    if top == "journal":
        files.append(folder / ("retain_pair.xum" if candidate else "retain.xum"))
    else:
        files.append(HERE / "original/mirror/cell_pair.xum")
    initial, edited = partition(top), partition(top, True)
    base = request(work, files, initial[2])
    write_rows(work, edited[2], "new.jsonl")
    path = work / base["top"]
    text = path.read_text()
    new = upgrade(text, top, candidate)
    change = dict(base, overlays={str(path): new}, sim="new.jsonl")
    mutations = list(faults(text, top, candidate))
    requests = [base, base, change, base]
    for _, broken, _ in mutations:
        requests.extend([dict(base, overlays={str(path): broken}), base])
    first, repeat, hot, undo, *others = session(work, exe, requests)
    require(first["ok"] and hot["ok"], (first.get("diagnostic"), hot.get("diagnostic")))
    require(not repeat["rebuilt"] and repeat["plan_reused"], top)
    same(repeat, first)
    same(undo, first)
    same(hot, session(work, exe, [change])[0])
    rejected = {}
    for (name, broken, wanted), req, bad, restored in zip(
            mutations, requests[4::2], others[::2], others[1::2], strict=True):
        same(bad, session(work, exe, [req])[0])
        rejected[name] = rejection(work, bad, broken, wanted)
        same(restored, first)
    old = inspect(first, top, candidate, False)
    updated = inspect(hot, top, candidate, True)
    unchanged = set(first["artifacts"]["ir"]["definitions"]) - {top}
    require(set(hot["reused"]) == unchanged and len(hot["rebuilt"]) == 2, hot["rebuilt"])
    if candidate:
        isolated(work, exe, base, first, mutations[0])
    old.update(replay(work, exe, base, first, initial, old["state_bits"]))
    path.write_text(new)
    updated.update(replay(work, exe, change, hot, edited, updated["state_bits"]))
    return dict(start=old, edited=updated, faults=rejected, rebuilt=len(hot["rebuilt"]),
                reused=len(hot["reused"]))


def changes(arm, start, folder):
    files = sorted(p.name for p in start.glob("*.xum"))
    require({p.name for p in folder.iterdir()} == {*files, "start", "end"}, arm)
    edits = {}
    for name in files:
        a, b = ((p / name).read_text().splitlines() for p in (start, folder))
        if a == b:
            continue
        added = removed = 0
        for op, i, j, k, m in SequenceMatcher(None, a, b).get_opcodes():
            if op != "equal":
                removed += j-i
                added += m-k
        edits[name] = dict(added=added, removed=removed)
        if name == "gauge.xum":
            require(a[:1] == b[:1] and a[3:] == b[3:], "non-table edit")
        elif arm == "candidate":
            require(name == "slot.xum" and a[:8] == b[:8] and a[-4:] == b[-4:], name)
        else:
            require(name == "calibrate.xum" and a[:11] == b[:11] and a[-4:] == b[-4:], name)
    return edits


def draft(arm, compilers):
    start = HERE / "edit" / arm
    folder = submitted(HERE / "answers") / arm / "1"
    elapsed = int((folder / "end").read_text()) - int((folder / "start").read_text())
    require(0 < elapsed <= 900_000_000_000, elapsed)
    results = dict(elapsed_ns=elapsed, changes=changes(arm, start, folder))
    for top, case, state in (("calibrate", calibrate, 20), ("gauge", gauge, 0)):
        exe = compilers[top]
        names = [top + ".xum"] + (["slot.xum"] if top == "calibrate" else [])
        old, new = case(), case(True)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            req = request(work, [start / f for f in names], old[2])
            write_rows(work, new[2], "new.jsonl")
            before, bad = session(work, exe, [req, dict(req, sim="new.jsonl")])
            require(before["ok"] and before["trace"] == expected(old[2]), top)
            diag = bad["diagnostic"]
            if top == "calibrate":
                fault = dict(index=4, phase="after", signal="view_a", expected=0, actual=223)
                require(diag["code"] == "E_MISMATCH" and fault.items() <= diag["event"].items(), diag)
            else:
                fault = dict(index=2, code="E_VECTOR", value=2047)
                require(diag["code"] == "E_VECTOR" and diag["event"]["index"] == 2
                        and "marks=2047" in diag["message"], diag)
            req = request(work, [folder / f for f in names], new[2])
            reply, = session(work, exe, [req])
            report = replay(work, exe, req, reply, new, state)
            if top == "calibrate":
                require(before["artifacts"]["netmap"]["paths"] ==
                        reply["artifacts"]["netmap"]["paths"], arm)
            results[top] = dict(report, template_fault=fault)
            if top == "calibrate" and arm == "candidate":
                # After scoring, distinguish the cost of grouping two types from AND ordering.
                slot = work / "slot.xum"
                slot.write_text(replace(slot.read_text(), "enabled & !tune_only & program_both",
                                        "enabled & (program_both & !tune_only)"))
                regrouped, = session(work, exe, [req])
                results["regrouped"] = replay(work, exe, req, regrouped, new, state)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--tables", type=Path, help="use a separate frozen table compiler")
    parser.add_argument("--baseline", type=Path, help="compile the original partitions with this binary")
    args = parser.parse_args()
    types = args.compiler.resolve(strict=True)
    tables = (args.tables or args.compiler).resolve(strict=True)
    compilers = dict(journal=types, mirror=tables, calibrate=types, gauge=tables)
    results = {}
    for top in ("journal", "mirror"):
        both = results[top] = {}
        for candidate in (False, True):
            exe = compilers[top] if candidate or not args.baseline else args.baseline.resolve(strict=True)
            with TemporaryDirectory() as tmp:
                both["migrated" if candidate else "original"] = migration(Path(tmp), exe, top, candidate)
        for stage in ("start", "edited"):
            for key in ("costs", "steps", "observations", "state_bits"):
                require(both["original"][stage][key] == both["migrated"][stage][key], (top, stage, key))
    results["edits"] = {arm: draft(arm, compilers) for arm in ("candidate", "plain")}
    require(results["edits"]["candidate"]["regrouped"]["costs"] ==
            results["edits"]["plain"]["calibrate"]["costs"], "unexplained gate cost")
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
