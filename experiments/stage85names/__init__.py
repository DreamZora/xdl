"""Read-only E_NAME experiment on one explicit, flat set of Xumi modules."""
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.editor.syntax import IDENT, _tokens

HERE = Path(__file__).resolve().parent


def digest(text):
    return sha256(text.encode()).hexdigest()


def check(condition, message):
    if not condition:
        raise ValueError(message)


def inspect(exe, top, files, targets=()):
    """Recompile a snapshot from scratch, never read dependencies from the caller's tree."""
    check(top in files and all(f and Path(f).name == f and f.endswith(".xum") for f in files),
          "pass unique .xum basenames")
    request = dict(version=1, top=top, libs=[f for f in files if f != top], emit=list(targets))
    with TemporaryDirectory() as work:
        for name, text in files.items():
            (Path(work)/name).write_bytes(text.encode())
        out = subprocess.run([exe.resolve(), "--session-v1"], cwd=work, capture_output=True,
                             input=(json.dumps(request)+"\n").encode(), timeout=15)
    result = json.loads(out.stdout)
    check(not out.stderr and result["version"] == 1 and type(result["ok"]) is bool
          and out.returncode == int(not result["ok"]), "invalid V1 result")
    return result


def locate(top, files, diagnostic):
    check(diagnostic["code"] == "E_NAME", "other diagnostic")
    error = diagnostic["primary"]
    match = re.fullmatch(rf"expected an identifier, got ({IDENT}) \(reserved word\)", diagnostic["message"])
    check(match and error, "keep original declaration hint or other error")
    word = match[1]
    owners, outputs, drives, users = {}, [], [], []
    used = set()
    for name, text in files.items():
        tokens = list(_tokens(text.split("\n")))
        seq = [t[0] for t in tokens]
        check(len(seq) > 2 and seq[0] == "module" and seq.count("module") == 1
              and seq[1] not in owners, "need unique, explicit modules")
        check(not {"if", "for", "interface", "record"}.intersection(seq), "unsupported scope")
        used.update(seq)
        owners[seq[1]] = name
        calls = {}
        for i, token in enumerate(seq):
            if token == "inst":
                check(i+4 < len(seq) and seq[i+2] == "=" and seq[i+4] in ("(", "[")
                      and seq[i+1] not in calls, "unsupported instance")
                calls[seq[i+1]] = seq[i+3]
        for i, (token, row, start) in enumerate(tokens):
            if token != word or i == 0:
                continue
            site = dict(file=name, line=row+1, column=start+1, end_column=start+1+len(word))
            if seq[i-1] == ".":
                check(i >= 2 and seq[i-2] in calls and (i < 3 or seq[i-3] != "."),
                      "unresolved selection")
                users.append((calls[seq[i-2]], seq[i-2], site))
            elif seq[i-1] == "out" and seq[i+1:i+2] == [":"]:
                outputs.append(site)
            elif seq[i-1] == "drive" and seq[i+1:i+2] == ["="]:
                drives.append(site)
            elif seq[i-1] in ("let", "reg", "in", "const", "inst"):
                raise ValueError("ambiguous declaration")

    check(error in [site for _, _, site in users], "stale or unsupported first error")
    check(len(outputs) == len(drives) == 1 and outputs[0]["file"] == drives[0]["file"]
          and outputs[0]["file"] != top, "need a unique internal output and driver")
    check(all(owners.get(owner) == outputs[0]["file"] for owner, _, _ in users), "different owners")
    base = suggested = word+"_data"
    suffix = 0
    while suggested in used:
        suffix += 1
        suggested = f"{base}_{suffix}"
    return dict(original=word, proposed=suggested, declaration=outputs[0], drive=drives[0],
                callers=[dict(instance=inst, site=site) for _, inst, site in users])


def sites(proposal):
    return [proposal["declaration"], proposal["drive"], *(r["site"] for r in proposal["callers"])]


def preview(files, proposal):
    lines = {k: v.split("\n") for k, v in files.items()}
    for s in sorted(sites(proposal), key=lambda s: s["column"], reverse=True):
        content = lines[s["file"]]
        n, start, end = s["line"]-1, s["column"]-1, s["end_column"]-1
        text = content[n]
        check(text[start:end] == proposal["original"], "stale location")
        content[n] = text[:start]+proposal["proposed"]+text[end:]
    return {k: "\n".join(v) for k, v in lines.items()}


def hint(exe, top, files):
    result = inspect(exe, top, files)
    reply = dict(first=result.get("diagnostic"), snapshot={k: digest(v) for k, v in files.items()})
    if result["ok"]:
        return reply
    try:
        proposal = locate(top, files, result["diagnostic"])
    except ValueError as e:
        return dict(reply, reason=str(e))
    trial = inspect(exe, top, preview(files, proposal), ["ir"])
    if not trial["ok"]:
        return dict(reply, checked=False, next=trial["diagnostic"], unverified=proposal)
    # A spelling that happens to compile is insufficient. Resolve each
    # proposed port and every caller in the elaborated graph.
    defs = trial["artifacts"]["ir"]["definitions"]
    name = proposal["proposed"]
    source = proposal["declaration"]["file"]
    for item in proposal["callers"]:
        inst = item["instance"]
        instances = [v["instances"].get(inst) for v in defs.values()
                     if v["source"] == item["site"]["file"]]
        if not instances or any(not i or i["outputs"].get(name) != f"{inst}.{name}"
                                or defs[i["definition"]]["source"] != source for i in instances):
            return dict(reply, reason="unverified caller")
    return dict(reply, checked=True, review=proposal)
