"""Cross-check an LSP session, V1 overlays and independent saved builds."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns, sleep

from xumi_tools.coverage import require
from xumi_tools.editor.text import apply_changes, path_of, line_range
from ...stage74edits import wire
from ...stage74edits.measure import launch, finish, timeout
from ...stage86edits import CACHE
from ...stage86edits.measure import exchange
from ...stage90debug.editor import Editor
from ...stage90resident.run import resident
from . import TOP, LEAF, WINDOW, ORIGINAL, CYCLE, ROUNDS, oracle, expected

EMIT = ["source-graph", "signature", "ir", "sv", "v", "rtlil", "gates", "netmap"]


def check_outputs(artifacts, lanes, module, instance, field, width):
    signature = artifacts["signature"]
    require(set(artifacts) == set(EMIT) and signature["inputs"]["samples"]["width"] == lanes * 3
            and signature["parameters"] == {"N": lanes}, "incorrect specialization")
    design = artifacts["netmap"]
    key = module + "$W$3"
    pin = "src_" + field
    leaf = design["definitions"][key]
    record = leaf["signals"]["check"]
    require((record["lsb"], record["msb"]) == (0, width - 1), "record width")
    group, = leaf["interface_pins"].items()
    require(group[0] == pin and group[1]["path"] == "src." + field and group[1]["role"] == "sink",
            "missing or outdated interface field")
    names = {f"{instance}$gen${i}" for i in range(lanes)}
    require(design["paths"] == {"watch": "watch", **{"watch." + n: key for n in names}},
            "wrong generated instances")
    calls = design["definitions"]["watch"]["instances"]
    require(set(calls) == names and all(
        c["pins"][pin]["references"] == ["samples"] and c["source"]["line"] == 6
        for c in calls.values()), "call mapping")


def common(reply):
    return {k: v for k, v in reply.items() if k not in CACHE}


class Workspace(Editor):
    def begin(self, stack, compiler):
        self.setUp()
        stack.callback(self.doCleanups)
        self.compiler = compiler
        self.live, self.versions, self.guards = {}, {}, []
        self.snapshots = {}
        shutil.copytree(WINDOW, self.root, dirs_exist_ok=True)
        self.saved = Path(stack.enter_context(TemporaryDirectory()))
        for n in (2, 3):
            self.snapshots[n] = expected(n)
            vectors = b"".join(wire(r) for r in oracle(n))
            for folder in (self.root, self.saved):
                (folder / f"{n}.jsonl").write_bytes(vectors)
        self.original = self.files_on_disk()
        self.start("--compiler-session", "persistent", "--project", self.root/"xumi.toml",
                   compiler=compiler)
        self.update(TOP)
        self.update(LEAF)
        self.child, = self.children()
        self.hot = stack.enter_context(launch(compiler, self.root))

    def files_on_disk(self):
        return {p.name: p.read_bytes() for p in self.root.iterdir()}

    def children(self):
        pid = self.proc.pid
        return list(map(int, Path(f"/proc/{pid}/task/{pid}/children").read_text().split()))

    def memory(self):
        self.assertEqual(self.children(), [self.child])
        self.assertTrue(Path(f"/proc/{self.child}/exe").samefile(self.compiler))
        return dict(lsp=resident(self.proc.pid), compiler=resident(self.child))

    def diagnostics(self, uri, version=None):
        issues = super().diagnostics(uri, version)
        if issues:
            self.first = perf_counter_ns()
        return issues

    def location(self, point):
        path = point["file"]
        line = point["line"] - 1
        text = self.live[path].splitlines()[line]
        return dict(uri=self.source_uri(path), range=line_range(
            line, text, point["column"] - 1, point["end_column"] - 1))

    def check_fault(self, issue, diagnostic, fault, instance):
        path, code, token = fault
        self.assertEqual(diagnostic["code"], code)
        primary = diagnostic["primary"]
        self.assertEqual(primary["file"], path)
        line = self.live[path].splitlines()[primary["line"] - 1]
        self.assertEqual(line[primary["column"] - 1:primary["end_column"] - 1], token)
        self.assertEqual(issue["range"], self.location(primary)["range"])
        secondary = diagnostic["secondary"]
        related = [dict(location=self.location(secondary), message="Related source")] if secondary else []
        self.assertEqual(issue.get("relatedInformation", []), related)
        self.assertEqual(issue["message"].replace(str(self.root) + "/", ""), diagnostic["message"])
        self.assertEqual(issue["data"], dict(instance=diagnostic["instance"], params=diagnostic["params"]))
        self.assertEqual(issue["data"], dict(instance=f"watch.{instance}$gen$0", params={"W": 3}))

    def step(self, label, file, text, *, lanes=2, module="limit", instance="probe", field="value",
             width=3, fault=None):
        request = dict(version=1, top=TOP, libs=[LEAF], emit=EMIT, sim=f"{lanes}.jsonl")
        self.first = None
        start = perf_counter_ns()
        issue = self.update(file, text, fault=fault[:2] if fault else None)
        notified = perf_counter_ns() - start
        overlays = {str(self.root / k): v for k, v in self.live.items()}
        live = json.loads(exchange(self.hot, wire(dict(request, overlays=overlays))))
        self.assertEqual(live["ok"], not fault)
        if fault:
            self.assertNotIn("artifacts", live)
            self.check_fault(issue, live["diagnostic"], fault, instance)
        else:
            self.assertEqual(live["trace"], self.snapshots[lanes])
            check_outputs(live["artifacts"], lanes, module, instance, field, width)
        checked = perf_counter_ns() - start
        for path, content in self.live.items():
            (self.saved / path).write_text(content)
        with launch(self.compiler, self.saved) as cold:
            saved = json.loads(exchange(cold, wire(request)))
            finish(cold, bool(fault))
        self.assertEqual(common(live), common(saved))
        self.assertEqual(self.files_on_disk(), self.original)
        row = dict(step=label, versions=self.versions.copy(), notifications_ns=notified)
        if fault:
            row.update(first_ns=self.first - start, error=live["diagnostic"])
        else:
            row.update(correct_ns=checked, samples=len(live["trace"])-1,
                       paths=live["artifacts"]["netmap"]["paths"], reused=live["reused"])
        return row, common(live)

    def format_leaf(self):
        options = dict(textDocument=dict(uri=self.source_uri(LEAF)),
                       options=dict(tabSize=4, insertSpaces=True))
        edit, = self.request("textDocument/formatting", **options)
        result = apply_changes(self.live[LEAF], [dict(text=edit["newText"], range=edit["range"])])
        self.assertEqual(result, ORIGINAL[LEAF])
        row, reply = self.step("formatted", LEAF, result)
        self.assertEqual(self.request("textDocument/formatting", **options), [])
        return row, reply

    def definition(self, name):
        at = self.at(TOP, name + "[W")
        self.assertEqual(self.request("textDocument/definition", **at),
                         self.location(dict(file=LEAF, line=1, column=8, end_column=8 + len(name))))
        return at

    def rename(self):
        at = self.definition("limit")
        ticket = self.request("textDocument/prepareRename", **at)
        self.assertEqual(ticket["placeholder"], "limit")
        self.refuse("rename", dict(at, newName="accept"),
                    "E_NAME: expected an identifier, got accept (reserved word)")
        self.assertEqual(self.request("textDocument/prepareRename", **at), ticket)
        edit = self.request("textDocument/rename", **at, newName="threshold")
        result = {}
        for change in edit["documentChanges"]:
            doc = change["textDocument"]
            file = path_of(doc["uri"]).name
            self.assertNotIn(file, result)
            self.assertEqual(doc, dict(uri=self.source_uri(file), version=self.versions[file]))
            patch, = change["edits"]
            result[file] = apply_changes(self.live[file], [dict(text=patch["newText"], range=patch["range"])])
        self.assertEqual(result, {k: v.replace("limit[", "threshold[") for k, v in ORIGINAL.items()})
        return result


def exercise(compiler):
    with ExitStack() as stack:
        binary = compiler.stat()
        version = subprocess.check_output([compiler, "--version"], text=True).strip()
        stack.callback(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, timeout))
        editor = Workspace()
        editor.begin(stack, compiler)
        memory = dict(open=editor.memory())
        edits = []

        def apply(*args, **kwargs):
            row, reply = editor.step(*args, **kwargs)
            edits.append(row)
            return reply

        baseline = apply("repeat", TOP, ORIGINAL[TOP])
        dirty = ORIGINAL[LEAF].replace("    drive hit = ", " drive   hit=")
        apply("spaces", LEAF, dirty)
        row, clean = editor.format_leaf()
        edits.append(row)
        require(clean == baseline, "format changed results")
        new = editor.rename()
        apply("caller_first", TOP, new[TOP], fault=(TOP, "E_MODULE", "threshold"))
        apply("rename", LEAF, new[LEAF], module="threshold")
        editor.definition("threshold")
        wide = new[LEAF].replace("Reading", "Measure").replace("level: uint[W]", "level: uint[W + 1]")
        apply("narrow_source", LEAF, wide, fault=(LEAF, "E_TYPE", "value"))
        fixed = wide.replace("let check:", "let zero: uint[W] = 0\n    let check:")
        fixed = fixed.replace("src.value)", "src.value +& zero)")
        apply("resize", LEAF, fixed, module="threshold", width=4)
        typed = fixed.replace("value", "payload")
        apply("field_first", LEAF, typed, fault=(TOP, "E_PORT", "src.value"))
        settings = dict(module="threshold", instance="scan", field="payload", width=4)
        two = new[TOP].replace("probe", "scan").replace("src.value", "src.payload")
        three = two.replace("N: pos = 2", "N: pos = 3")
        stale = three.replace("src.payload", "src.value")
        expanded = apply("expand", TOP, three, lanes=3, **settings)
        apply("bad_record", LEAF, typed.replace("check.level", "check.lavel"), lanes=3,
              fault=(LEAF, "E_FIELD", "lavel"), **settings)
        require(apply("repair", LEAF, typed, lanes=3, **settings) == expanded, "failed recovery")
        shrunk = apply("shrink", TOP, two, **settings)
        samples = []
        first_error = None
        for _ in range(ROUNDS):
            error, _ = editor.step(CYCLE[0], TOP, stale, lanes=3, **settings,
                                   fault=(TOP, "E_PORT", "src.value"))
            fix, good = editor.step(CYCLE[1], TOP, three, lanes=3, **settings)
            undo, back = editor.step(CYCLE[2], TOP, two, **settings)
            if first_error is None:
                first_error = error["error"]
            require(error["error"] == first_error, "stale port changed diagnostics")
            require(good == expanded and back == shrunk, "repeat changed response")
            samples.append([error["first_ns"], error["notifications_ns"],
                            fix["notifications_ns"], fix["correct_ns"],
                            undo["notifications_ns"], undo["correct_ns"]])
        apply("restore_leaf", LEAF, new[LEAF], instance="scan", fault=(TOP, "E_PORT", "src.payload"))
        apply("restore_caller", TOP, new[TOP], module="threshold")
        apply("undo_caller_first", TOP, ORIGINAL[TOP], fault=(TOP, "E_MODULE", "limit"))
        require(apply("undo", LEAF, ORIGINAL[LEAF]) == baseline, "different initial result after undo")
        editor.definition("limit")
        memory["before_idle"] = editor.memory()
        sleep(1)
        memory["idle_1s"] = editor.memory()
        require(apply("wake", TOP, ORIGINAL[TOP]) == baseline, "reply changed after idle")
        finish(editor.hot, True)
        editor.shutdown()
        require(binary == compiler.stat(), "compiler changed during run")
        return dict(compiler=version, python=sys.version.split()[0], edits=edits, memory_kib=memory,
                    repeated_ns=samples, repeated_error=first_error,
                    reserved=next(g for g in editor.guards if g.get("method") == "rename"),
                    rename={file: 1 for file in new})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    print(json.dumps(exercise(parser.parse_args().compiler.resolve()), indent=2, ensure_ascii=False))
