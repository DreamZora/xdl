"""Run in a fresh Python process. Only import the archived checker and its dependencies."""
from contextlib import contextmanager
from functools import cache
import json
import os
from pathlib import Path
import subprocess
import sys

# -I excludes both the working checkout and this driver's directory.
sys.path.insert(0, str(Path.cwd()))

from experiments.evidence import ROOT
from experiments.stage196.harness import Kit, SOURCE, emit
from experiments.stage194.targets import (
    artix, cv_bank, cv_gpio, cv_logic_link, cv_options, cv_periphery, cv_transport, cv_window,
    xc7_combined, xc7_feedback, xc7_io, xc7_pads, xc7_stepdown, xc7_transport,
)
from experiments.stage194.targets.common import Audit, REVISIONS, check
from experiments.stage194.targets.xray import __main__ as xray_reader, pads

family, checker, gitdir, root, upstream = sys.argv[1:]
root, upstream = Path(root), Path(upstream)
check("archived modules", ROOT, Path.cwd())
check("archive without checkout", (ROOT / ".git").exists(), False)


def upstream_source(project, revision):
    src = upstream / ".worktrees/upstream" / (project + "-" + revision[:8])
    actual = subprocess.check_output(["git", "-C", src, "rev-parse", "HEAD"], text=True).strip()
    check(project + " revision", actual, revision)
    subprocess.run(["git", "-C", src, "diff", "--quiet", "HEAD", "--"], check=True)
    return src


@cache
def raw(source, path):
    if source == "mistral":
        return (mistral / path).read_bytes()
    # Only pinned raw data is cached between runs. Neither a compiled
    # description nor an image, frame dump or check result is shared.
    check("public data", source, "xray")
    return Audit().data(source, path)


class Tables(Audit):
    def data(self, source, path):
        self.inputs.append(f"https://raw.githubusercontent.com/{REVISIONS[source]}/{path}")
        return raw(source, path)


@contextmanager
def stage(base, name, program, **details):
    print(program[:9], name, flush=True)
    dest = base / name
    dest.parent.mkdir(exist_ok=True)
    audit = Tables()
    report = dict(revision=program, input_revision=checker, checker_revision=checker,
                  status="failed", inputs=audit.inputs, rejections=audit.rejections, **details)
    try:
        yield Kit(exe, dest.parent, "interpreter"), audit, report
        check(name+" finished", report["status"], "pass")
    except Exception as exc:
        report.update(status="failed", failure=str(exc)[:1600])
        raise
    finally:
        emit(dest, report)


def artix_run(out, revision):
    # Use the unmodified upstream binary and checkout, but never overwrite a
    # prior application's part file, frames, wrong-ID probe or packet.
    work = out / "xray"
    work.mkdir()
    for name in ("build", ".worktrees"):
        (work / name).symlink_to(upstream / name, target_is_directory=True)
    details = dict(database=REVISIONS["xray"], bitread=xc7_stepdown.BITREAD)
    with stage(out, "xc7-combined/report.json", revision) as args:
        xc7_combined.exercise(*args)
    with stage(out, "xc7-transport/report.json", revision) as (kit, _, report):
        xc7_transport.exercise(kit, report)
    with stage(out, "xc7-transport/xray.json", revision, **details,
               part=artix.PART, decoded={}) as (kit, audit, report):
        xray_reader.exercise(kit.out, work, audit, report)
        report.update(status="pass", start_command=False, timing="not_verified", board="not_run")
    with stage(out, "xc7-io/report.json", revision, device_baseline=xc7_io.BASELINE) as args:
        # The pinned reader uses git cat-file for its 944fff30 historical
        # input only. Refer to the original repository, not a cloned .git.
        os.environ["GIT_DIR"] = gitdir
        try:
            xc7_io.exercise(*args)
        finally:
            del os.environ["GIT_DIR"]
    with stage(out, "xc7-transport/pads.json", revision) as (kit, _, report):
        xc7_pads.exercise(kit, report)
    with stage(out, "xc7-transport/xray-pads.json", revision, **details,
               part=artix.PART, decoded={}) as (kit, audit, report):
        pads.exercise(kit.out, work, audit, report)
    for name, module in (("xc7-stepdown", xc7_stepdown), ("xc7-feedback", xc7_feedback)):
        with stage(out, name+"/report.json", revision, **details) as (kit, audit, report):
            module.exercise(kit, work, audit, report)


def cyclone_run(out, revision):
    # Build the actual sector selectors and H3 prerequisite consumed by
    # core_oracle. cv_window.main uses the launcher's git HEAD as identity;
    # call its public reader and physical checks with the real program ID.
    with stage(out, "cv-window.json", revision) as (kit, audit, report):
        source = (cv_bank.HERE.parent / "cv-window/device.toml").read_bytes()
        folder = out / "cv-window"
        report["compile"] = kit.command(folder, {SOURCE: source}, "device", "compile",
                                         "data", "--out", "out")
        package = json.loads((folder / "work/out/device.pir.json").read_bytes())
        check("compiled source", package["source"] == source.decode(), True)
        groups, coords, polarity = cv_window.oracle(audit)
        count, paths = cv_window.compare(groups, polarity, *cv_window.unpack(package, groups))
        h3 = report["h3_projection"] = {}
        cv_logic_link.exercise(exe, out/"cv-logic-link", groups, h3)
        check("H3 replay", h3["status"], "pass")
        report.update(status="pass", codes_checked=count, inverting_paths=paths, cram_xy=coords,
                      selectors=groups, driver_inverted=polarity)
    for name, module in (("cv-bank", cv_bank), ("cv-transport", cv_transport),
                         ("cv-periphery", cv_periphery)):
        with stage(out, name+"/report.json", revision) as args:
            module.exercise(*args)
    for name, module in (("cv-options", cv_options), ("cv-gpio", cv_gpio)):
        with stage(out, name+"/report.json", revision) as (kit, audit, report):
            module.exercise(kit, audit, report, mistral, upstream / "build/mistral-cv/mistral-cv")


if family == "xc7":
    upstream_source("prjxray", xc7_stepdown.BITREAD)
    run = artix_run
else:
    mistral = upstream_source("mistral", REVISIONS["mistral"].split("/")[-1])
    run = cyclone_run

failed = []
for role, info in json.loads((root / "programs.json").read_bytes()).items():
    exe = Path(info["executable"])
    try:
        run(root / role, info["revision"])
    except Exception as exc:
        failed.append((role, str(exc)[:1600]))
        print(f"{family} {role}: {exc}", file=sys.stderr)
if failed:
    raise RuntimeError(failed)
