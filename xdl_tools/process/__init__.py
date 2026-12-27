"""Run trusted EDA tools against named inputs, with a separate record per attempt."""
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import shutil
from subprocess import Popen
import sys
from tempfile import mkdtemp


@dataclass(frozen=True)
class Attempt:
    directory: Path
    report: dict

    @property
    def status(self):
        return self.report["status"]

    def log(self, stream):
        return (self.directory / stream).read_text(errors="replace")


class ToolFailure(RuntimeError):
    def __init__(self, attempt):
        self.attempt = attempt
        detail = attempt.report
        excerpt = (detail.get("diagnostic") or detail.get("launch_error")
                   or attempt.log("stderr")[:512] or attempt.log("stdout")[:512])
        super().__init__(f"{attempt.status}, exit {detail['returncode']}, "
                         f"record {attempt.directory}\n{excerpt}")


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


# Icarus runtime errors can appear on stdout and still leave a zero exit.
ERROR = re.compile(rb"^\s*(?:[^\r\n]*?:\d+(?::\d+)?:\s*)?"
                   rb"(?:ERROR:|FATAL:|syntax error\b|%Error(?:-[A-Z0-9_]+)?:)", re.I)


def diagnostic(directory):
    for stream in ("stderr", "stdout"):
        with (directory / stream).open("rb") as f:
            for line in f:
                if ERROR.match(line):
                    return line[:512].decode(errors="replace").rstrip()
    return None


def classify(report):
    if report.get("launch_error"):
        return "launch_error"
    if report["cancelled"]:
        return "cancelled"
    if report["timeout"]:
        return "timeout"
    if report["signal"]:
        return "signal"
    if report["diagnostic"]:
        return "diagnostic"
    if report["returncode"]:
        return "exit_error"
    if report["orphan_pids"]:
        return "orphan"
    if report["missing"]:
        return "missing_output"
    if report["invalid_stdout"]:
        return "invalid_output"
    return "ok"


def execute(directory, *argv, records, inputs, outputs=(), timeout=30,
            expected_stdout=None, time_report=None, replay_of=None):
    """Keep an isolated input copy, working files, logs and a machine-readable outcome.

    Filenames are local to the working directory. Arguments and executables are
    trusted. A record directory is explicit, never inferred from user sources.
    """
    if sys.platform != "linux" or not Path("/proc/thread-self/children").is_file():
        raise RuntimeError("process supervision needs Linux with procfs")
    if not argv or not isfinite(timeout) or timeout <= 0:
        raise ValueError("expected command and positive finite timeout")
    files = [*inputs, *outputs]
    if (any(not name or name in (".", "..") or Path(name).name != name for name in files)
            or len(set(files)) != len(files) or (time_report and time_report not in outputs)):
        raise ValueError("use distinct local input and output filenames")
    records = Path(records).resolve()
    records.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix="attempt-", dir=records))
    saved = root / "inputs"
    work = root / "work"
    saved.mkdir()
    work.mkdir()
    hashes = {}
    for name in inputs:
        shutil.copyfile(Path(directory) / name, saved / name)
        hashes[name] = digest(saved / name)
        shutil.copyfile(saved / name, work / name)
    args = list(map(os.fspath, argv))
    tool = shutil.which(args[0])
    if tool:
        args[0] = os.path.abspath(tool)
    request = dict(argv=args, inputs=hashes, outputs=list(outputs), timeout=timeout,
                   executable_sha256=digest(Path(tool)) if tool else None,
                   expected_stdout=expected_stdout, time_report=time_report, replay_of=replay_of)
    save(root / "request.json", request)
    supervisor = Path(__file__).with_name("_supervisor.py").resolve()
    proc = Popen([sys.executable, "-I", str(supervisor), str(os.getpid())],
                 cwd=root, start_new_session=True)
    try:
        code = proc.wait()
    except BaseException:
        proc.terminate()
        proc.wait()
        raise
    if code:
        raise RuntimeError(f"process supervisor failed with exit {code}, record {root}")

    report = json.loads((root / "observation.json").read_bytes())
    code = report["returncode"]
    number = -code if code and code < 0 else None
    # GNU time returns 128+signal for a signalled subprocess. A bare 139
    # could be an ordinary exit, so require its explicit independent report.
    if time_report and (work / time_report).is_file():
        match = re.search(rb"^Command terminated by signal (\d+)$",
                          (work / time_report).read_bytes(), re.M)
        if match and code == 128 + int(match[1]):
            number = int(match[1])
    report["signal"] = number
    report["diagnostic"] = diagnostic(root)
    report["outputs"] = {name: digest(work / name) for name in outputs
                         if not (work / name).is_symlink() and (work / name).is_file()
                         and (work / name).stat().st_size}
    report["missing"] = sorted(set(outputs) - report["outputs"].keys())
    report["invalid_stdout"] = False
    if expected_stdout is not None:
        text = (root / "stdout").read_text(errors="replace").strip()
        if not text:
            report["missing"].append("<stdout>")
        elif text != expected_stdout:
            report["invalid_stdout"] = True
    report["status"] = classify(report)
    save(root / "result.json", report)
    return Attempt(root, report)


def replay(record, *, timeout=None):
    """Run a trusted local request again. Never edit the previous attempt."""
    root = Path(record).resolve()
    request = json.loads((root / "request.json").read_bytes())
    if any(digest(root / "inputs" / name) != want for name, want in request["inputs"].items()):
        raise ValueError("recorded input changed")
    if (request["executable_sha256"]
            and digest(Path(request["argv"][0])) != request["executable_sha256"]):
        raise ValueError("recorded executable changed")
    return execute(root / "inputs", *request["argv"], records=root.parent,
                   inputs=request["inputs"], outputs=request["outputs"],
                   timeout=request["timeout"] if timeout is None else timeout,
                   expected_stdout=request["expected_stdout"], time_report=request["time_report"],
                   replay_of=str(root))


def checked(directory, *argv, records, inputs, outputs=(), validate=None, **options):
    """Publish only validated outputs. Keep failure evidence, drop successful scratch files."""
    attempt = execute(directory, *argv, records=records, inputs=inputs, outputs=outputs, **options)
    if attempt.status not in ("ok", "invalid_output"):
        raise ToolFailure(attempt)
    text = attempt.log("stdout")
    if validate is not None:
        try:
            validate(text)
        except ValueError as exc:
            attempt.report.update(status="invalid_output", reason=str(exc))
            save(attempt.directory / "result.json", attempt.report)
            raise ValueError(f"{exc}, record {attempt.directory}") from exc
    if attempt.status != "ok":
        raise ToolFailure(attempt)
    for name in outputs:
        shutil.copyfile(attempt.directory / "work" / name, Path(directory) / name)
    shutil.rmtree(attempt.directory)
    return text
