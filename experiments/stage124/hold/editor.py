"""Operate the public editor protocol; do not call implementation helpers."""
from contextlib import contextmanager
import json
from shutil import copytree

from experiments.editor.test_server import LspClient, span
from experiments.stage90editor.test_packages import Packages
from experiments.stage96.runner import equal

from .fixtures import AFFECTED, CHANGES, DELAYED, HERE, OUTPUTS


@contextmanager
def editor(exe, folder, name):
    client = LspClient()
    client.setUp()
    try:
        copytree(HERE / folder, client.root, dirs_exist_ok=True)
        client.top = client.root / name
        client.start("--project", client.root / "xumi.toml", "--compiler-session", "persistent",
                     compiler=exe)
        client.open(client.top.as_uri(), client.top.read_text())
        notices = Packages.refresh(client)
        for notice in notices.values():
            equal(notice["diagnostics"], [], "opening diagnostics")
        yield client
        client.shutdown()
        equal(client.top.read_bytes(), (HERE / folder / name).read_bytes(), "saved leaf changed")
    finally:
        client.doCleanups()


def doc(client, version):
    return dict(uri=client.top.as_uri(), version=version)


def edit(client, version, source):
    client.change(client.top.as_uri(), version, dict(text=source))
    notices = Packages.refresh(client)
    notice, = notices.values()
    equal(notice["uri"], client.top.as_uri(), version)
    equal(notice["version"], version, version)
    return notice


def capture(client):
    reply = client.request("xumi/hardwareBaseline", textDocument=doc(client, 1))
    token = reply["baseline"]
    equal(isinstance(token, str) and bool(token), True, "baseline ID")
    return token


def stale(client, token, version):
    client.send("xumi/hardwareDiff", dict(textDocument=doc(client, version), baseline=token), id=7)
    reply = client.receive()
    equal((reply["id"], reply["error"]["code"]), (7, -32801), "stale request")
    equal("result" in reply, False, "unexpected result on stale request")


def fault(client, name, result, notice):
    issue, = notice["diagnostics"]
    equal(issue["code"], "E_CONSTRAINT", name)
    equal(issue["range"], span(2 if name == "reject" else 4, 2, 7), name)
    equal(issue["data"], dict(instance="rain.harbor.probe", params={"W": 7}), name)
    call, = issue["relatedInformation"]
    equal(call["location"], dict(uri=(client.root / "reach.xum").as_uri(), range=span(4, 13, 18)),
          name)
    equal(result["status"], "invalid", name)
    equal("diff" in result, False, "stale hardware")
    equal(result["diagnostics"], [dict(uri=notice["uri"], diagnostic=issue)], name)
    return dict(status="invalid", code=issue["code"], **issue["data"], range=issue["range"])


def impact(client, name, result, changed):
    equal(result["status"], "ok", name)
    equal(result["diagnostics"], [], name)
    diff = result["diff"]
    equal(diff["format"], "xumi-diff-v1", name)
    equal(diff["changed"], changed, name)
    old, new = [diff[side]["metrics"]["register_bits"] for side in ("old", "new")]
    equal((old, new), (18, 33 if changed else 18), name)
    for side in ("old", "new"):
        # Gated history is measured in accepted readings, not fixed clock cycles.
        outputs = diff[side]["outputs"]
        equal({k: v["latency"] for k, v in outputs.items()}, dict.fromkeys(OUTPUTS), name)

    def location(point, line, col):
        equal((point["source"], point["line"], point["column"]), (str(client.top), line, col), name)
        equal(point["location"], dict(uri=client.top.as_uri(), range=span(line-1, col-1, col)), name)

    changes = {c["path"]: c for c in diff["changes"]}
    equal(len(changes), len(diff["changes"]), name)
    expected = {p + suffix for p in AFFECTED for suffix in (".previous", ".mark")}
    equal(set(changes), expected if changed else set(), name)
    if changed:
        for path, width in AFFECTED.items():
            reg = changes[path + ".previous"]
            equal((reg["kind"], reg["old"], reg["new"]["type"]), ("register", None, f"Uint({width})"), name)
            location(reg["new"], 6, 13)
            pin = changes[path + ".mark"]
            equal(pin["kind"], "driver", name)
            for side, line, signal in (("old", 7, "latest"), ("new", 9, "previous")):
                equal(pin[side]["drive"], f"{signal}:Uint({width})", name)
                location(pin[side], line, 22)
    return dict(status="ok", changed=changed, old=old, new=new, paths=sorted(changes))


def survey(exe, history):
    report = {}
    with editor(exe, "rain", "gauge.xum") as client:
        token = capture(client)
        for version, (name, source) in enumerate(CHANGES.items(), 1):
            if version > 1:
                notice = edit(client, version, source)
                stale(client, token, version - 1)
            result = client.request("xumi/hardwareDiff", textDocument=doc(client, version),
                                    baseline=token)
            uri = client.top.as_uri()
            equal(result["baseline"], token, name)
            equal(result["root"], (client.root / "rain.xum").as_uri(), name)
            equal(result["baselineVersions"], {uri: 1}, name)
            equal(result["versions"], {uri: version}, name)
            if name in ("reject", "moved"):
                report[name] = fault(client, name, result, notice)
            else:
                if version > 1:
                    equal(notice["diagnostics"], [], name)
                for key in ("rebuilt", "reused"):
                    equal(result["edit"][key], history[name][key], (name, key))
                report[name] = impact(client, name, result, source == DELAYED)
        watch = client.root / "watch.xum"
        watch.write_text(watch.read_text().replace("elapsed +% 1", "elapsed +% 2"))
        stale(client, token, version)
    return report


def packet(exe, diff):
    with editor(exe, "edit", "lot.xum") as client:
        if diff:
            token = capture(client)
        notice = edit(client, 2, (HERE / "edit/draft.xum").read_text())
        equal(notice["diagnostics"], [], "draft")
        result = {"publishDiagnostics": notice}
        if diff:
            response = client.request("xumi/hardwareDiff", textDocument=doc(client, 2), baseline=token)
            equal(response["status"], "ok", "draft diff")
            result["hardwareDiff"] = response["diff"]
        # The only normalization in the two question packets is the disposable root.
        text = json.dumps(result, ensure_ascii=False)
        return json.loads(text.replace(client.root.as_uri(), "file:///project")
                          .replace(str(client.root), "/project"))
