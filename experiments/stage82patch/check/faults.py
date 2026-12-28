"""Apply source mutations to scratch copies, then restore in one live V1 session."""
import json
from shutil import copyfile
from subprocess import Popen, PIPE

from ...stage7d.check_session import request
from ..oracle import fingerprint, replay
from . import FILES, FORMATS, command, digest, expected, interpret, require, run, stimuli
from .hardware import hardware


def mutations(modified):
    top, bank, flow = FILES
    enable = "!rst & wr_valid" if modified else "wr_valid & !rst"
    edits = {
        "reset_write": [(top, enable, "wr_valid"),
                        (top, "wr_mask = wr_mask,", "wr_mask = rst ? 4095 : wr_mask,")],
        "lose_refill": [(flow, "ready ? rd_valid : full", "ready ? (rd_valid & !full) : full")],
        "alias": [(top, "rd_addr = rd_addr,", "rd_addr = rd_addr >= 6 ? (rd_addr ^ 6) : rd_addr,")],
        "ignore_mask": [(top, "wr_mask = wr_mask,", "wr_mask = wr_mask | 4095,")],
        "stall_writes": [(top, "drive wr_ready = !rst", "drive wr_ready = flow.rd_ready"),
                         (top, enable, "wr_valid & flow.rd_ready")],
    }
    if modified:
        edits.update(
            read_new=[(bank, "rd_bypass ? merged", "(wr_enable & (rd_addr == wr_addr) & "
                       "(rd_addr < 6)) ? merged")],
            ignore_post=[(top, "rd_post & !illegal", "(rd_post & 0) & !illegal")],
            whole_word=[(bank, "rd_bypass ? merged", "rd_bypass ? wr_data")],
            zero_mask=[(top, " & (wr_mask != 0)", "")])
    else:
        edits["read_new"] = [(bank, "read_old(", "read_new(")]
    return edits


def apply(clean, work, edits):
    work.mkdir()
    for file in FILES:
        copyfile(clean/file, work/file)
    for file, old, new in edits:
        path = work/file
        src = path.read_text()
        require(src.count(old) == 1, (path, old))
        path.write_text(src.replace(old, new))
    return {file: digest(work/file) for file in FILES if digest(work/file) != digest(clean/file)}


def warm(session, work, source, rows=None):
    for name in FILES:
        copyfile(source/name, work/name)
    kinds = ["ir", "map", "netmap", *FORMATS]
    reply = request(session, dict(version=1, top=FILES[0], libs=FILES[1:],
                                  emit=kinds, events="events.jsonl"))
    if rows is None:
        require(not reply["ok"] and set(reply) == {"version", "ok", "diagnostic"}, reply.keys())
        return reply["diagnostic"]
    require(reply["ok"] and reply["top"] == "PatchTop", reply.get("diagnostic"))
    # Compare all outputs and all artifact bytes/JSON values against fresh processes.
    observations = expected(rows)
    trace = [dict(event=i, after=values) for i, values in enumerate(observations, 1)]
    trace.append(dict(status="ok", checked=0, engine="interpreter", events=len(observations)))
    require(reply["trace"] == trace, f"{source}: warm trace")
    for kind in kinds:
        text = (source/(kind+".out")).read_text()
        value = text if kind in FORMATS else json.loads(text)
        require(reply["artifacts"][kind] == value, (source, "warm artifact", kind))
    return fingerprint([reply["artifacts"], reply["trace"]])


def exercise(clean, exe, modified, reference):
    rows = replay(modified)[0]
    work = clean.parent/"faults"
    work.mkdir()
    session_dir = work/"live"
    session_dir.mkdir()
    stimuli(session_dir, rows)
    profile = {}
    with Popen([exe, "--session-v1"], cwd=session_dir, stdin=PIPE, stdout=PIPE, stderr=PIPE) as proc:
        try:
            baseline = warm(proc, session_dir, clean, rows)
            for name, edits in mutations(modified).items():
                variant = work/name
                files = apply(clean, variant, edits)
                stimuli(variant, rows)
                changed = replay(modified, name)[0]
                first = interpret(variant, exe, modified, rows, changed)
                require(first == reference[name], (name, first, reference[name]))
                data = hardware(variant, exe, modified, rows, first, changed)
                built = warm(proc, session_dir, variant, changed)
                restored = warm(proc, session_dir, clean, rows)
                require(built != baseline == restored, (name, "restore"))
                profile[name] = dict(edits=files, first=first, warm=built, restored=restored,
                                     trace=data["results"]["v"]["trace"])
                print(clean.parent.name, name, first, flush=True)
            invalid = work/"width"
            apply(clean, invalid, [(FILES[0], "out rsp_data: uint[12]", "out rsp_data: uint[11]")])
            out, err = run(invalid, "reject", *command(exe), "--emit", "ir", code=1)
            diag = warm(proc, session_dir, invalid)
            loc = diag["primary"]
            require(not out and diag["code"] == "E_TYPE" and loc["file"] == FILES[0] and
                    err.startswith(f'{FILES[0]}:{loc["line"]}:{loc["column"]}: E_TYPE: {diag["message"]}'),
                    (diag, err))
            restored = warm(proc, session_dir, clean, rows)
            require(restored == baseline, "restore after rejection")
            proc.stdin.close()
            require(proc.wait(timeout=15) == 1 and not proc.stderr.read() and not proc.stdout.read(),
                    "V1 exit after rejection")
        finally:
            if proc.poll() is None:
                proc.kill()
    return dict(baseline=baseline, detected=profile, rejected=dict(width=diag, restored=restored),
                model_only=sorted(set(reference)-profile.keys()))
