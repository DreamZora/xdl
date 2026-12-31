"""Complete package builds use only manifest inputs. Never pass image CLI flags here."""
import json

from xumi_tools.project import build, resolve
from xumi_tools.project.manifest import digest
from .fixtures import ARCHIVE, IMAGES, LAYOUTS, require

UNITS = {"pipeline", "machine", "@root"}


def check_lock(path, compiler, key):
    project = resolve(path, compiler=compiler)
    project.verify_lock()
    units = project.units()
    require(set(units) == UNITS, units.keys())
    expected = ARCHIVE["projects"][key]["images"]
    files = {k: path.parent / v for k, v in IMAGES.items()}
    for name, unit in units.items():
        require(unit.local_images == (files if name == "machine" else {}), name)
        require(unit.images == ({} if name == "pipeline" else files), name)
        require(unit.image_paths() == ({} if name == "pipeline" else IMAGES), name)
    records = project.records()
    lock = json.loads(project.lockfile.read_bytes())
    require("images" not in lock and "images" not in records["@root"] and
            "images" not in lock["packages"]["pipeline"], lock)
    machine = lock["packages"]["machine"]
    require(machine == records["machine"], machine)
    for image, file in IMAGES.items():
        record = dict(path=file, sha256=expected[image])
        require(machine["images"][image] == record and
                machine["sha256"][file] == digest(files[image]) == expected[image], record)
    return digest(project.lockfile)


def states(units, changed):
    expected = {k: ("rebuilt" if k in changed else "reused") for k in UNITS}
    actual = {k: info["state"] for k, info in units.items()}
    require(actual == expected, (actual, expected))
    return actual


def check_traces(units, counts):
    require(not units["machine"]["traces"] and not units["pipeline"]["traces"], counts)
    traces = units["@root"]["traces"]
    require(traces.keys() == counts.keys(), counts)
    for test, count in counts.items():
        info = traces[test]
        require(info == dict(status="ok", engine="interpreter", events=count, checked=count,
                             sha256=info["sha256"]) and len(info["sha256"]) == 64, info)
    return traces


def layouts(base, paths, compiler):
    results = {}
    for key, path in paths.items():
        # Isolated caches ensure that the 63,362 events actually execute.
        cache = base / "cache" / key
        result = build(path, compiler, write_lock=True, cache=cache, events=True)
        cold = result.report["units"]
        states(cold, UNITS)
        counts = LAYOUTS[key]["events"]
        traces = check_traces(cold, counts)
        lock = check_lock(path, compiler, key)
        hot = build(path, compiler, locked=True, cache=cache, events=True)
        states(hot.report["units"], set())
        require(check_traces(hot.report["units"], counts) == traces, key)
        require(hot.artifacts == result.artifacts, f"{key} stale artifact")
        for unit in ("pipeline", "machine"):
            separate = build(path, compiler, locked=True, unit=unit, events=True)
            required = {"pipeline"} if unit == "pipeline" else {"pipeline", "machine"}
            require(set(separate.report["units"]) == required, unit)
            for name in required:
                require(separate.report["units"][name]["sha256"] == cold[name]["sha256"], unit)
        results[key] = dict(lock=lock, traces=traces, artifacts={
            name: item["sha256"] for name, item in cold.items()})
        print(key, "project", sum(counts.values()), "events", flush=True)
    return results
