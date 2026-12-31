import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from xumi_tools.project import build, resolve
from .test_manifest import FIXTURE, REPO, ProjectCase

COMPILER = Path(os.environ.get("XUMI_COMPILER", REPO / "target/release/xumi"))


class BuildCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.cache = self.work / "cache"
        shutil.copyfile(self.fixture.with_suffix(".lock"), self.path.with_suffix(".lock"))

    def compare(self, rebuilt, **kwargs):
        warm = build(self.path, COMPILER, cache=self.cache, **kwargs)
        cold = build(self.path, COMPILER, locked=True, unit=kwargs.get("unit"))
        self.assertEqual(cold.artifacts, warm.artifacts)
        units = warm.report["units"]
        self.assertEqual({k for k, v in units.items() if v["state"] == "rebuilt"}, rebuilt)
        self.assertEqual({k: dict(v, state="rebuilt") for k, v in units.items()},
                         cold.report["units"])
        return warm


class BuildTests(BuildCase):
    def test_independent_unit_and_working_tree(self):
        project = resolve(self.path)
        pristine = project.source.read_text()
        project.source.write_text("unfinished")
        serial = self.compare({"serial", "queue"}, unit="serial")
        self.assertEqual(set(serial.report["units"]), {"queue", "serial"})
        project.source.write_text(pristine)
        before = self.compare({"grant", "@root"})
        self.assertEqual(before.report["units"]["@root"]["traces"]["first"]["samples"], 35)
        self.assertEqual(self.compare(set()).artifacts, before.artifacts)
        original = build(REPO / "examples/round_robin/xumi.toml", COMPILER)
        self.assertEqual(before.report["units"]["@root"]["traces"],
                         original.report["units"]["@root"]["traces"])
        project.source.write_text("// move locations\n" + pristine)
        edited = self.compare({"@root"})
        self.assertNotEqual(edited.artifacts["sv"], before.artifacts["sv"])
        project.source.write_text(pristine)
        self.assertEqual(self.compare(set()).artifacts, before.artifacts)
        self.assertEqual(build(self.fixture, COMPILER, cache=self.cache).report["units"]["@root"]["state"],
                         "reused")

    def test_replay_failure_preserves_lock_and_cache(self):
        baseline = self.compare({"@root", "grant", "queue", "serial"})
        grant = self.work / "examples/round_robin/Grant.xum"
        source = grant.read_text()
        grant.write_text(source.replace("!valid_a | prefer_b", "!valid_a | !prefer_b"))
        entries = set(self.cache.iterdir())
        warm = self.rejects("E_MISMATCH", build, self.path, COMPILER, cache=self.cache, write_lock=True)
        cold = self.rejects("E_MISMATCH", build, self.path, COMPILER, write_lock=True)
        self.assertEqual(warm.context, cold.context)
        fault = warm.context["diagnostic"]["event"]
        self.assertEqual((fault["index"], fault["phase"], fault["signal"],
                          fault["expected"], fault["actual"]), (9, "after", "source_b", 0, 1))
        self.assertEqual(set(self.cache.iterdir()), entries)
        grant.write_text(source)
        self.assertEqual(self.compare(set()).artifacts, baseline.artifacts)

    def test_shared_package_edit_and_stale_cache(self):
        first = self.compare({"@root", "grant", "queue", "serial"})
        self.queue.write_text(self.queue.read_text().replace("valid_in & ready", "ready & valid_in"))
        self.rejects("E_LOCK", build, self.path, COMPILER, cache=self.cache)
        edited = self.compare({"queue", "serial", "@root"}, write_lock=True)
        self.assertNotEqual(first.artifacts["ir"], edited.artifacts["ir"])
        key = edited.report["units"]["serial"]["key"]
        entry = self.cache / (key + ".json")
        row = json.loads(entry.read_bytes())
        row["result"]["artifacts"]["sv"] = "stale"
        entry.write_text(json.dumps(row))
        self.rejects("E_CACHE", build, self.path, COMPILER, cache=self.cache)
        entry.unlink()
        self.compare({"serial"})

    def test_no_transitive_visibility_or_accidental_sibling(self):
        source = self.path.read_text()
        self.path.write_text("\n".join(row for row in source.splitlines() if not row.startswith("queue =")))
        error = self.rejects("E_VISIBILITY", build, self.path, COMPILER, write_lock=True)
        self.assertEqual(error.context["provider"], "queue")
        self.path.write_text(source)
        serial = self.path.with_name("serial.toml")
        serial.write_text(serial.read_text().split("[dependencies]")[0])
        error = self.rejects("E_MODULE", build, self.path, COMPILER, write_lock=True)
        self.assertEqual(error.context["unit"], "serial")
        self.assertIn("Fifo2", str(error))

    def test_module_conflict_wrong_top_and_incomplete_trace(self):
        source = self.path.read_text()
        shutil.copyfile(self.queue, self.path.with_name("duplicate.xum"))
        self.path.write_text('libs = ["duplicate.xum"]\n' + source)
        duplicate = self.rejects("E_MODULE", build, self.path, COMPILER)
        self.assertIn("Fifo2", str(duplicate))
        self.path.write_text(source.replace("RoundRobinTx", "Wrong", 1))
        self.rejects("E_TOP", build, self.path, COMPILER)
        self.path.write_text(source)
        trace = resolve(self.path).tests["first"]
        rows = trace.read_text().splitlines()
        rows[0] = json.dumps({"inputs": json.loads(rows[0])["inputs"]})
        trace.write_text("\n".join(rows) + "\n")
        self.rejects("E_TRACE", build, self.path, COMPILER)

    def test_cli(self):
        command = [sys.executable, "-m", "xumi_tools.project", self.path, "--locked"]
        inputs = subprocess.check_output([*command, "--inputs"], cwd=REPO)
        self.assertEqual(json.loads(inputs)["status"], "not_run")
        cmd = [*command, "--compiler", COMPILER, "--unit", "queue", "--emit", "signature"]
        self.assertEqual(json.loads(subprocess.check_output(cmd, cwd=REPO))["module"], "Fifo2")
        self.queue.write_text("bad")
        result = subprocess.run(cmd, cwd=REPO, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stderr)["code"], "E_LOCK")
        self.assertFalse(result.stdout)

    def test_target_lock_includes_files_without_running_them(self):
        project = resolve(REPO / "examples/targets/xumi.toml")
        for file in project.files():
            dest = self.work / file.relative_to(REPO)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, dest)
        manifest = self.work / project.manifest.relative_to(REPO)
        script = manifest.with_name("paths.tcl")
        script.write_text("this is not Tcl")
        build(manifest, COMPILER, write_lock=True)
        script.write_text("changed")
        failure = self.rejects("E_LOCK", build, manifest, COMPILER)
        self.assertEqual(failure.context["changed"],
                         ["target", "packages", "demo-opensta", "files", "script", "sha256"])

    def test_two_projects_share_only_the_same_units(self):
        self.compare({"@root", "grant", "queue", "serial"})
        other = build(FIXTURE / "rig/xumi.toml", COMPILER, cache=self.cache)
        self.assertEqual({k for k, v in other.report["units"].items() if v["state"] == "reused"},
                         {"queue", "serial"})
        flat = build(REPO / "experiments/hierarchy_probe/rig/xumi.toml", COMPILER)
        self.assertEqual(other.report["units"]["@root"]["traces"],
                         flat.report["units"]["@root"]["traces"])

    def test_legacy_inputs(self):
        from experiments.example_history import ROOT as original
        from experiments.stage52.fixtures import materialize

        cases = {"experiments/project_manifest/pipe": 101, "experiments/hierarchy_probe/rig": 96,
                 "examples/targets": 2, "examples/stage9b": 48, "examples/stage10": 6,
                 "examples/stage11": 4, "experiments/targets7": 0}
        with materialize(original) as migrated:
            for directory, count in cases.items():
                with self.subTest(directory=directory):
                    root = migrated if directory.startswith("examples/") else REPO
                    result = build(root / directory / "xumi.toml", COMPILER, events=directory == "examples/stage10")
                    traces = result.report["units"]["@root"]["traces"]
                    self.assertEqual(sum(trace["checked"] for trace in traces.values()), count)


class RigTests(BuildCase):
    fixture = FIXTURE / "rig/xumi.toml"

    def test_private_edit_failure_recovery(self):
        old = self.compare({"@root", "lanes", "count", "serial", "queue", "monitor"})
        module = self.work / "examples/edge_detect/next.xum"
        source = module.read_text()
        module.write_text(source.replace("sample_in & !previous", "!previous & sample_in"))
        edited = self.compare({"lanes", "@root"}, write_lock=True)
        self.assertEqual(old.report["units"]["lanes"]["signature"],
                         edited.report["units"]["lanes"]["signature"])
        self.assertNotEqual(old.artifacts["ir"], edited.artifacts["ir"])
        self.assertEqual(edited.report["units"]["@root"]["traces"]["first_frames"]["samples"], 96)
        lock = self.path.with_suffix(".lock")
        last = lock.read_bytes()
        entries = set(self.cache.iterdir())
        module.write_text(source.replace("sample_in & !previous", "missing & !previous"))
        warm = self.rejects("E_NAME", build, self.path, COMPILER, cache=self.cache, write_lock=True)
        cold = self.rejects("E_NAME", build, self.path, COMPILER, write_lock=True)
        self.assertEqual(warm.context, cold.context)
        self.assertEqual(warm.context["diagnostic"]["primary"]["line"], 9)
        self.assertEqual(warm.context["unit"], "lanes")
        self.assertEqual(lock.read_bytes(), last)
        self.assertEqual(set(self.cache.iterdir()), entries)
        module.write_text(source)
        restored = self.compare(set(), write_lock=True)
        self.assertEqual(restored.artifacts, old.artifacts)

    def test_private_access_denied(self):
        top = resolve(self.path).source
        top.write_text(top.read_text().replace("inst p = Dual",
                       "inst e = EdgeDetect(clk = clk, rst = rst, sample_in = a)\n        inst p = Dual"))
        error = self.rejects("E_VISIBILITY", build, self.path, COMPILER)
        self.assertEqual(error.context["provider"], "lanes")
        self.assertEqual(error.context["primary"]["line"], 4)
