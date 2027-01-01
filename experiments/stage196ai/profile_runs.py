"""Run one independent group in a fresh native workspace and retain per-run observations."""
import json

from . import profile_fabric as fabric
from .profile_reader import DUAL, PROFILES, REVISION, ranking, read, require, selection


def implement(native, name, out, *, device="packed", override=None, locked=False, original=False):
    project, config = name.split(".")
    if original:
        project = f"original/{project}"
    args = ["implement", f"{project}/xumi.toml", "--config", config, "--device-data", device,
            "--pins", "pins.json", "--seed", "1", "--out", out]
    if override:
        args.extend(["--opt", override])
    if locked:
        args.append("--locked")
    return native.run(*args)


def effective(settings, config):
    if config in settings:
        return settings[config], "config"
    if "project" in settings:
        return settings["project"], "project"
    return None, None


class BadManifest(Exception):
    pass


class Runs:
    def __init__(self, native, task, files, choices):
        self.n = native
        self.task = task
        self.choices = choices
        self.files = files
        self.inputs = fabric.inputs(task, files)
        self.history = []
        self.errors = {}

    def fail(self, name, diagnostic):
        self.errors.setdefault(name, diagnostic)

    def run(self, name, *, override=None, period=1000, locked=False, reject=None, gap=False,
            original=False):
        out = f"bundle{len(self.history)}"
        path = self.n.root / out
        entry = dict(name=name, period_ps=period, override=override, locked=locked)
        if original:
            entry["original"] = True
        self.history.append(entry)
        project, config = name.split(".")
        assignments = self.task.projects[project].initial if original else self.choices[project]
        opt, source = (override, "cli") if override else effective(assignments, config)
        result = implement(self.n, name, out, device="gap" if gap else "packed",
                           override=override, locked=locked, original=original)
        if reject:
            require(result.returncode == 1 and not result.stdout and reject in result.stderr
                    and not path.exists(), name, reject, result.stderr, result.returncode)
            entry["rejected"] = reject
            if reject == "no eligible candidate":
                line = result.stderr.splitlines()[-1]
                prefix = "E_IMPLEMENT: no eligible candidate: "
                require(line.startswith(prefix), line)
                policy = json.loads(line.removeprefix(prefix))
                entry.update(selection(self.task, opt, period, policy, gap))
                entry["reason"] = policy["candidates"][0]["rejected"][0]
            return None
        if result.returncode:
            diagnostic = result.stderr.strip()
            require(not path.exists(), "published on failure", name)
            entry["diagnostic"] = diagnostic
            if locked and "E_LOCK" in diagnostic:
                require("implementation" in diagnostic, name, "unrelated lock rejection", diagnostic)
                self.fail(name + ".lock", diagnostic)
                return None
            if "E_MANIFEST" in diagnostic:
                self.fail(project + ".manifest", diagnostic)
                raise BadManifest
            raise RuntimeError((name, result.returncode, diagnostic, result.stdout))
        report = (path / "report.json").read_text()
        require(json.loads(result.stdout) == json.loads(report), name, "report mismatch")
        observed = read(self.task, path, config, period, opt, source, self.inputs["part/device.toml"])
        entry.update(observed)
        if not override and not original:
            target, origin = effective(self.task.projects[project].target, config)
            expected = ranking(self.task, target)[0]
            want = len(set(expected))
            if observed["occupied"] != want:
                self.fail(name + ".occupied",
                          f"{name}：实际占 {observed['occupied']} 席，应为 {want} 席（{target}）。")
            if tuple(observed["drivers"].values()) != expected:
                self.fail(name + ".drivers", f"{name}：两路实际驱动不符合 {target}。")
            if observed.get("profile") != target:
                self.fail(name + ".profile",
                          f"{name}：实际档位 {observed.get('profile') or '未设置'}，要求 {target}。")
            if observed.get("source") != origin:
                self.fail(name + ".source", f"{name}：{target} 应来自 {origin}。")
        # Exact bytes, not just an equal latency, are required after a withdrawal.
        return tuple((path / item).read_bytes() for item in ("image.bit", "layout.json", "circuit.json"))

    def integrity(self, name, baseline):
        board = self.n.root / "pins.json"
        board.write_text(fabric.pins(self.task, "wrong_package"))
        self.run(name, reject="target part/package mismatch")
        board.write_text(self.inputs["pins.json"])
        require(self.run(name) == baseline, name, "package recovery")
        packed = self.n.root / "packed/device.pir.json"
        original = packed.read_bytes()
        damaged = original.replace(b"integer ps", b"integer fs", 1)
        require(damaged != original, "missing source in compiled package")
        packed.write_bytes(damaged)
        self.run(name, reject="source_sha256: integrity mismatch")
        packed.write_bytes(original)
        require(self.run(name) == baseline, name, "pack recovery")

    def sweep(self, baseline):
        task = self.task
        name = task.probe
        project, _ = name.split(".")
        top = self.n.root / project / "pair.xum"
        changed = self.run(name, override=task.override)
        if task.name == "P6":
            require(self.run("coral.spur") == baseline["coral.spur"], "override leaked across projects")
        require(self.run(name) == baseline[name], name, "withdrawal")
        for period in (1000, (task.shared + task.dual) // 2, task.dual - 1):
            top.write_text(fabric.top(task, period))
            for option in PROFILES:
                if period < task.dual:
                    self.run(name, override=option, period=period, reject="no eligible candidate")
                else:
                    delivery = self.run(name, override=option, period=period)
                    if period == 1000 and option == task.override:
                        require(delivery == changed, name, "unstable override")
                    if period < 1000:
                        require(tuple(self.history[-1]["drivers"].values()) == DUAL,
                                option, period, "only D can meet this budget")
        top.write_text(fabric.top(task))
        fabric.put(self.n.root, {"gap/device.toml": fabric.device(task, gap=True)})
        for option in PROFILES:
            self.run(name, override=option, gap=True, reject="no eligible candidate")
        require(self.run(name, override=task.override) == changed, name, "timing recovery")
        require(self.run(name) == baseline[name], name, "profile recovery")

    def originals(self, baseline):
        # Re-run the pre-refactor projects, never use their outputs to decide
        # the truth function, placement or timing expected of a submission.
        before = self.task.start
        before.update({f"{p}/pair.xum": fabric.top(self.task) for p in self.task.projects})
        fabric.put(self.n.root / "original", before)
        for name in baseline:
            if self.run(name, original=True) != baseline[name]:
                self.fail(name + ".refactor", f"{name}：重构前后交付不同。")

    def locks(self, baseline):
        # Freeze from the specified values in a separate directory, not from
        # the answer. Try an incompatible valid override only against a live lock.
        projects = {name.split(".")[0] for name in baseline}
        for project in sorted(projects):
            path = f"{project}/xumi.toml"
            signed = f"signed/{project}"
            fabric.put(self.n.root, {f"{signed}/xumi.toml": self.task.solution[path],
                                     f"{signed}/pair.xum": fabric.top(self.task)})
            result = self.n.run("project", f"{signed}/xumi.toml", "--write-lock")
            result.check_returncode()
            raw = (self.n.root / signed / "xumi.lock").read_bytes()
            target = self.task.projects[project].target
            expected = dict(opt=target["project"], revision=REVISION)
            local = {k: v for k, v in target.items() if k != "project"}
            if local:
                expected["config"] = local
            require(json.loads(raw)["implementation"] == expected, "issued lock", expected)
            lock = self.n.root / project / "xumi.lock"
            lock.write_bytes(raw)
            for name, previous in baseline.items():
                key, config = name.split(".")
                if key != project:
                    continue
                current = self.run(name, locked=True)
                if current is None:
                    continue
                require(current == previous, name, "locked result differs")
                wanted, _ = effective(target, config)
                conflict = self.task.override if name == self.task.probe else next(
                    profile for profile in PROFILES if profile != wanted)
                require(conflict != wanted, name, "invalid lock counterexample")
                self.run(name, locked=True, override=conflict,
                         reject=f"E_LOCK: --opt {conflict} differs from the locked implementation")
                require(self.run(name, locked=True) == previous and lock.read_bytes() == raw,
                        name, "lock recovery")

    def check(self, index):
        task = self.task
        fabric.put(self.n.root, {**self.inputs, **self.files})
        result = self.n.run("device", "compile", "part", "--out", "packed")
        result.check_returncode()
        if task.name in ("P5", "P6"):
            for project, entries in self.choices.items():
                if len(entries) != 2 or "project" not in entries:
                    self.fail(project + ".structure", f"{project}：应仅有一项公共偏好、一个局部例外。")
        if index == 0:
            names = task.public
        elif index == 1:
            names = task.hidden
        elif task.name in ("P5", "P6"):
            names = (*task.public, *task.hidden)
        else:
            names = (task.probe,)
        compiled = True
        try:
            baseline = {name: self.run(name) for name in names}
            self.integrity(names[0], baseline[names[0]])
            if index == 2:
                self.sweep(baseline)
                if task.name in ("P5", "P6"):
                    self.originals(baseline)
            if index == 2 or (index == 1 and task.name == "P4"):
                self.locks(baseline)
        except BadManifest:
            compiled = False
        return dict(scope=True, syntax=True, compiled=compiled, ok=not self.errors,
                    failures=list(self.errors), error=next(iter(self.errors.values()), ""),
                    tools=self.n.tools, runs=self.history)
