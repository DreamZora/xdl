"""Run native example projects on Linux x86-64 without installing anything in the sandbox."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import tomllib


# Event traces include explicit clock levels. The project manifest does not encode this choice.
EVENTS = {
    "async_hierarchy", "clocks", "n5", "r8", "stage10", "stage58", "stage59",
    "stage61", "stage62flow", "stage62history", "stage62mul", "stage64", "stage65",
    "stage67", "stage8c", "storage", "tiny_tpu",
}


def sandbox(executable, output=None):
    command = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv"]
    for name in ("libc.so.6", "libm.so.6", "libgcc_s.so.1", "ld-linux-x86-64.so.2"):
        folder = "/lib64" if name.startswith("ld-") else "/lib/x86_64-linux-gnu"
        library = Path(folder) / name
        command.extend(("--ro-bind", library.resolve(strict=True), library))
    for folder in ("examples", "extensions", "stdlib"):
        command.extend(("--ro-bind", folder, "/project/" + folder))
    if output:
        command.extend(("--bind", output, "/out"))
    return [*command, "--ro-bind", executable, "/xumi", "--chdir", "/project", "/xumi"]


def check_sidecar(executable):
    with TemporaryDirectory() as folder:
        cmd = [*sandbox(executable, folder), "examples/blink/next.xum"]
        emit = [*cmd, "--emit", "sv", "--map", "-o", "/out/blink.sv"]
        verify = [*cmd, "--verify-map", "/out/blink.sv.map.json", "--verify-sv", "/out/blink.sv"]
        subprocess.run(emit, check=True, timeout=30)
        rtl = Path(folder, "blink.sv")
        original = rtl.read_bytes()
        if original != subprocess.check_output([*cmd, "--emit", "sv"], timeout=30):
            raise ValueError("single-target delivery changed the RTL")
        rtl.write_bytes(original + b"\n")
        stale = subprocess.run(verify, capture_output=True, timeout=30)
        if stale.returncode != 1 or stale.stdout or b"E_STALE_RTL" not in stale.stderr:
            raise ValueError("altered RTL was not rejected")
        rtl.write_bytes(original)
        if json.loads(subprocess.check_output(verify, timeout=30))["verified"] != ["map", "sv"]:
            raise ValueError("missing sidecar or RTL verification after recovery")


def check_project(command, path, manifest):
    configs = manifest.get("config", [])
    args = ["project", str(path)]
    if configs:
        args.append("--matrix")
    mode = "samples"
    if path.parent.name in EVENTS or path == Path("examples/std/events.toml"):
        mode = "events"
        args.append("--events")
    if path.with_suffix(".lock").is_file():
        args.append("--locked")

    print("xumi", *args, flush=True)
    report = json.loads(subprocess.check_output([*command, *args], timeout=120))
    rows = report["configs"] if configs else {"default": report}
    if report["status"] != "passed" or (configs and list(report["order"]) != [c["name"] for c in configs]):
        raise ValueError(f"{path}: failed or incomplete project execution")
    if len(rows) != (len(configs) or 1):
        raise ValueError(f"{path}: unexpected number of configurations")

    checked = 0
    for config in configs or [{"name": "default"}]:
        name = config["name"]
        row = rows[name]
        traces = row["units"][row["unit"]]["traces"]
        tests = config.get("tests", manifest.get("tests", {}))
        if row["status"] != "passed" or traces.keys() != tests.keys():
            raise ValueError(f"{path} [{name}]: expected tests {list(tests)}, got {list(traces)}")
        for test, vectors in tests.items():
            trace = traces[test]
            count = len((path.parent / vectors).read_bytes().splitlines())
            if not (count and trace["status"] == "ok" and trace["engine"] == "interpreter"
                    and trace["checked"] == trace[mode] == count):
                raise ValueError(f"{path} [{name}] {test}: expected {count} checked {mode}, got {trace}")
            checked += count
    if not checked and "package" not in manifest:
        raise ValueError(f"{path}: missing test vectors")
    return len(rows), checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    executable = parser.parse_args().compiler.resolve(strict=True)
    check_sidecar(executable)
    command = sandbox(executable)
    projects = configurations = checked = 0
    for path in sorted(Path("examples").rglob("*.toml")):
        manifest = tomllib.loads(path.read_text())
        if manifest.get("version") != 1 or "top" not in manifest or "source" not in manifest:
            continue
        rows, count = check_project(command, path, manifest)
        if count:
            projects += 1
            configurations += rows
            checked += count
    print(f"{projects} self-checking projects, {configurations} configurations, {checked} checked rows")
    if projects < 70 or configurations < 181 or checked < 15762:
        raise ValueError("example coverage decreased; check missing projects, test vectors or configurations")


if __name__ == "__main__":
    main()
