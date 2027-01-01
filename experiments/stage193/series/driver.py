"""Pair a live producer with a clean process on the same explicit inputs."""
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import groupby
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.evidence_output import new_report, save_report
from experiments.stage133bind.sandbox import libs
from experiments.stage175.native.verify import require
from experiments.stage193.__main__ import TIMER, TIMEOUT, reply, save


@dataclass(frozen=True)
class Edit:
    name: str
    top: str
    flags: tuple = ()
    reason: str = ""
    reject: str = ""
    device: str = "base"
    checkpoint: bool = False
    resume: str = ""
    period_ps: int = 100_000


def read(file):
    return json.loads(file.read_bytes())


class Producer:
    def __init__(self, exe, scratch, data, log, resident, resume=None):
        self.scratch = scratch
        self.resident = resident
        self.log = log
        self.child = None
        self.inputs = scratch / "input"
        self.inputs.mkdir()
        self.output = scratch / "out"
        self.output.mkdir()
        self.prefix = [
            "bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--tmpfs", "/tmp",
            "--ro-bind", exe, "/xumi", "--ro-bind", TIMER, "/time", *libs([exe, TIMER]),
            "--ro-bind", data, "/part", "--ro-bind", self.inputs, "/input",
            "--chdir", "/input", "--bind", self.output, "/out",
        ]
        if resume:
            self.prefix.extend(["--ro-bind", resume, "/prior.json"])
        self.prefix.extend(["/time", "-q", "-o", "/out/time", "-f", "%U %S %M %x",
                            "/xumi", "implement"])

    def finish(self, expected):
        child = self.child
        if child is None:
            return
        if not child.stdin.closed:
            child.stdin.close()
        try:
            code = child.wait(timeout=TIMEOUT)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()
            self.child = None
        diagnostic = (self.scratch / "stderr").read_text()
        save_report(new_report(self.log / "stderr"), diagnostic)
        require(code == expected, (code, diagnostic[-2000:]))
        user, system, peak, exit_code = (self.output / "time").read_text().split()
        require(int(exit_code) == expected and int(peak) > 0, (exit_code, peak))
        save(self.log / "process.json", dict(exit=code, user_s=float(user),
                                             system_s=float(system), peak_kib=int(peak)))
        return diagnostic

    def request(self, edit, row):
        # Only files under this temporary, read-only mount change between
        # messages. Keep the visible spelling identical for both arms.
        for file in self.inputs.rglob("*"):
            if file.is_file():
                file.unlink()
        shutil.copytree(row / "input", self.inputs, dirs_exist_ok=True)
        argv = [edit.top, "--seed", "1", "--pins", "pins.json", "--out", "/out/chip", *edit.flags]
        if self.resident:
            if edit.resume:
                argv += ["--resume", "/prior.json"]
            if edit.checkpoint:
                argv.append("--checkpoint")
        else:
            argv += ["--device-data", "/part"]
        save(row / "argv.json", argv)
        if self.child is None:
            command = self.prefix + (["--session", "--device-data", "/part"] if self.resident else argv)
            with (self.scratch / "stderr").open("xb") as errors:
                start = perf_counter_ns()
                self.child = subprocess.Popen(command, bufsize=0, stdin=subprocess.PIPE,
                                              stdout=subprocess.PIPE, stderr=errors)
        else:
            start = perf_counter_ns()
        if self.resident:
            self.child.stdin.write((json.dumps(argv) + "\n").encode())
        if edit.reject and not self.resident:
            # Rejections have no stdout. Stderr is a file, not an unbounded pipe.
            stdout, _ = self.child.communicate(timeout=TIMEOUT)
            elapsed = perf_counter_ns() - start
            require(not stdout, "output from a rejected command")
            error = self.finish(1)
            response = {"status": "failed", "error": error}
        else:
            raw = reply(self.child, start)
            elapsed = perf_counter_ns() - start
            response = json.loads(raw)
            if not self.resident:
                self.finish(0)
        save(row / "elapsed.json", dict(wall_ns=elapsed))
        chip = self.output / "chip"
        if edit.reject:
            require(response.get("status") == "failed" and edit.reject in response["error"]
                    and not chip.exists(), (edit.name, response))
            save(row / "rejection.json", response)
            return dict(wall_ns=elapsed, rejection=response["error"][:600])
        require(response["status"] == "ok", (edit.name, response))
        chip.rename(row / "chip")
        report = read(row / "chip/report.json")
        require(report == response and report["seed"] == 1 and report["implementation"] == "native"
                and report["pins"] == read(row / "input/pins.json")["pins"], edit.name)
        require((row / "chip/checkpoint.json").is_file() == (edit.checkpoint and self.resident),
                (edit.name, "unexpected checkpoint state"))
        return dict(wall_ns=elapsed, report=report)


@contextmanager
def isolated(exe, data, log, *, resident=False, resume=None):
    with TemporaryDirectory(dir=log) as tmp:
        process = Producer(exe, Path(tmp), data, log, resident, resume)
        try:
            yield process
        finally:
            process.finish(0)


def work(edit, report):
    inc = report["incremental"]
    timing = inc["timing"]
    frames = inc["transfer"]
    paths = len(report["timing_analysis"]["paths"])
    require(frames["frames"] == sum(frames[k] for k in
                                     ("reused_frames", "rebuilt_frames", "skipped_frames"))
            and report["image_bytes"] == frames["reused_bytes"] + frames["rebuilt_bytes"],
            (edit.name, frames))
    if edit.reason == "unchanged":
        require(inc["action"] == timing["action"] == "reuse" and timing["reused_paths"] == paths
                and timing["recomputed_paths"] == 0 and frames["rebuilt_frames"] == 0
                and frames["reused_bytes"] == report["image_bytes"], (edit.name, inc))
        if report["timing_analysis"].get("scenarios"):
            require(timing["reused_corners"] == ["bench"], timing)
    elif edit.reason == "branch":
        stats = report.get("router", {})
        require(inc["action"] == "repair" and inc["rewired_sinks"] == ["tag.I"]
                and stats["reused_sinks"] > 0 and stats["searched_sinks"] > 0
                and timing["reason"] == "routes" and 0 < timing["reused_paths"] < paths
                and timing["reused_paths"] + timing["recomputed_paths"] == paths
                and frames["rebuilt_frames"] > 0, (edit.name, inc, stats))
    elif edit.reason:
        require(inc["action"] == "rebuild" and edit.reason in inc["invalidated"]
                and timing["reused_paths"] == 0 and not timing["reused_corners"]
                and frames["reused_bytes"] == 0, (edit.name, inc))
    if inc["action"] == "rebuild":
        require(timing["action"] == "recompute" and timing["reused_paths"] == 0
                and not timing["reused_corners"] and frames["invalidated"] == "cold", inc)
    if edit.resume:
        require(inc["from"] == "checkpoint" and not inc["device_index_reused"]
                and frames["invalidated"] == "cold", inc)
    elif edit.reason != "initial":
        require(inc["from"] == "session" and inc["device_index_reused"], inc)
    return inc


def compare(edit, out, live, clean):
    result = dict(step=edit.name, live_ns=live["wall_ns"], clean_ns=clean["wall_ns"])
    if edit.reject:
        return dict(result, rejected=edit.reject, live_error=live["rejection"], clean_error=clean["rejection"])
    left, right = live["report"], clean["report"]
    for key in ("top", "part", "package", "revision", "data_sha256", "sources", "project",
                "timing_files", "pins", "constraints", "resources", "solver", "optimization"):
        require(left.get(key) == right.get(key), (edit.name, key))

    def same(filename):
        a, b = (out / arm / edit.name / "chip" / filename for arm in ("live", "clean"))
        return a.read_bytes() == b.read_bytes()

    require(same("circuit.json"), (edit.name, "netlist"))
    delta = work(edit, left)
    matched = same("layout.json")
    if matched:
        require(same("image.bit") and left["timing_analysis"] == right["timing_analysis"],
                (edit.name, "layout matches but timing or encoding differs"))
    else:
        require(edit.reason == "branch", (edit.name, "unexpected placement/routing change"))
    return dict(result, layout_equal=matched, image_equal=same("image.bit"), incremental=delta,
                router=left.get("router"), clean_router=right.get("router"))


def run(exe, devices, out, edits, stage):
    out.mkdir()
    observations = []
    with TemporaryDirectory() as temporary:
        paths = [shutil.copy(exe, Path(temporary) / name) for name in ("live", "clean")]
        for index, (device, jobs) in enumerate(groupby(edits, key=lambda item: item.device)):
            jobs = list(jobs)
            name = jobs[0].resume
            prior = out / "live" / name / "chip/checkpoint.json" if name else None
            log = out / f"session-{index}"
            log.mkdir()
            with isolated(paths[0], devices[device], log, resident=True, resume=prior) as session:
                for edit in jobs:
                    print(out.name, edit.name, flush=True)
                    live = out / "live" / edit.name
                    clean = out / "clean" / edit.name
                    live.mkdir(parents=True)
                    stage(edit, live / "input", devices[device])
                    shutil.copytree(live / "input", clean / "input")
                    first = session.request(edit, live)
                    with isolated(paths[1], devices[device], clean) as fresh:
                        second = fresh.request(edit, clean)
                    observation = compare(edit, out, first, second)
                    observations.append(observation)
                    save(live / "comparison.json", observation)
    net = 0
    changed = 0
    for edit, row in zip(edits, observations, strict=True):
        net += row["live_ns"] - row["clean_ns"]
        if not edit.reject and edit.reason not in ("initial", "unchanged"):
            changed += 1
        row.update(modifications=changed, cumulative_extra_ns=net)
    return dict(rows=observations, break_even_edits=next(
        (row["modifications"] for i, row in enumerate(observations)
         if max(r["cumulative_extra_ns"] for r in observations[i:]) <= 0), None))
