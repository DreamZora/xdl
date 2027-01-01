"""Record every invocation, including failure and unreached checks, in fresh directories."""
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tomllib

from experiments.evidence_output import new_report, save_report
from experiments.stage133bind.sandbox import isolate
from .relay.oracle import options, rank
from .replay import delta_vectors, relay_vectors

HERE = Path(__file__).resolve().parent
SOURCE = "data/device.toml"
PACK = "data/device.pir.json"


def emit(path, obj):
    save_report(new_report(path), json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def require(test, reason):
    if not test:
        raise ValueError(reason)


def project(group):
    base = HERE / group
    return {p.name: p.read_text() for p in base.iterdir()
            if p.suffix in (".xum", ".xumt") or p.name == "xumi.toml"}


def edit(text, old, new):
    require(text.count(old) == 1, f"ambiguous edit {old}")
    return text.replace(old, new)


def readback(image, model, flags, damaged=False):
    command = [sys.executable, "-B", "-m", "experiments.stage196.replay", str(image),
               model, *flags]
    result = subprocess.run(command, capture_output=True, text=True, timeout=20)
    emit(image.parent / "reader.json", dict(command=command, exit=result.returncode,
                                          stdout=result.stdout, stderr=result.stderr))
    if damaged:
        require(result.returncode == 1 and "ValueError:" in result.stderr,
                "reader accepted corrupt image or failed outside the check")
        return result.stderr.splitlines()[-1]
    require(result.returncode == 0, result.stderr[-1200:])
    return json.loads(result.stdout)


class Kit:
    def __init__(self, exe, output, engine):
        self.exe = exe.resolve(strict=True)
        self.out = output
        self.engine = engine
        self.cases = {}
        self.images = {}

    def run(self, key, check, *args, **kwargs):
        dest = self.out / key
        dest.mkdir(parents=True)
        try:
            info = check(dest, *args, **kwargs)
            row = dict(status="passed", result=info)
        except Exception as error:
            row = dict(status="failed", reason=f"{type(error).__name__}: {error}"[:1800])
        self.cases[key] = row
        emit(dest / "check.json", row)
        return row.get("result")

    def blocked(self, key, dependency):
        self.cases[key] = dict(status="not_run", dependency=dependency)

    def invoke(self, dest, inputs, args, reject=()):
        work = dest / "work"
        work.mkdir(parents=True)
        for name, contents in inputs.items():
            path = work / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(contents if isinstance(contents, bytes) else contents.encode())
        emit(dest / "command.json", dict(argv=["/xumi", *args], required_error=reject))
        result = subprocess.run([*isolate(self.exe, work), "/xumi", *args],
                                capture_output=True, text=True, timeout=60)
        emit(dest / "process.json", dict(exit=result.returncode, stdout=result.stdout,
                                         stderr=result.stderr))
        if reject:
            require(result.returncode == 1 and not result.stdout and
                    all(x in result.stderr for x in reject) and not (work / "out").exists(),
                    (args, reject, result.returncode, result.stderr[:900]))
            return result.stderr.strip()
        require(result.returncode == 0, (args, result.returncode, result.stderr[:900]))
        return result.stdout

    def source(self, dest, files, group, *, early=False, crossed=False, old=False):
        relay = group == "relay"
        vectors = list(relay_vectors() if relay else delta_vectors(early and not old))
        stimuli = "".join(json.dumps(dict(inputs=x)) + "\n" for x, _ in vectors)
        design = tomllib.loads(files["xumi.toml"])
        args = [design["source"], "--events", "pins.jsonl", "--engine", self.engine]
        for lib in design["libs"]:
            args.extend(["--lib", lib])
        if early:
            args.extend(["-P", "EARLY=true"])
        trace = self.invoke(dest, {**files, "pins.jsonl": stimuli}, args)
        rows = list(map(json.loads, trace.splitlines()))
        end = rows.pop()
        require(end == dict(status="ok", events=len(vectors), checked=0, engine=self.engine), end)
        differences = []
        for i, (row, (inputs, want)) in enumerate(zip(rows, vectors, strict=True), 1):
            require(row["event"] == i, (row, i))
            if want is not None and row["after"] != want:
                differences.append(dict(event=i, pins=inputs, expected=want, got=row["after"]))
        if old:
            require(differences and differences[0]["event"] == 5, differences[:1])
        elif crossed:
            if relay:
                require(differences and differences[0]["event"] == 8 and
                        differences[0]["got"]["chirp"] == 1, differences[:1])
            else:
                require(any(d["event"] == 13 and d["got"]["pulse"] == 0 for d in differences),
                        differences[:3])
        else:
            require(not differences, differences[:1])
        return dict(events=len(rows), first=differences[:1], mismatches=len(differences))

    def command(self, dest, inputs, *args, reject=()):
        reply = self.invoke(dest, inputs, list(args), reject)
        return reply if reject else json.loads(reply)

    def lock(self, dest, files):
        self.invoke(dest, files, ["project", "xumi.toml", "--write-lock"])
        require((dest / "work/xumi.lock").is_file(), "no lock")
        return "work/xumi.lock"

    def produce(self, dest, files, model, seed, config, *, opt=None, source="cli",
                flags=(), extra=(), reject=(), same_as=None, different_bit=None):
        args = ["implement", "xumi.toml", "--config", config, "--seed", str(seed),
                "--device-data", "data", "--pins", "pins.json", "--out", "out"]
        if opt and source == "cli":
            args += ["--opt", opt]
        result = self.invoke(dest, files, [*args, *extra], reject)
        if reject:
            if "no eligible candidate" in result:
                view = self.command(dest / "explain", {"failure.log": result},
                                    "device", "inspect", "--report", "failure.log")
                require(view["selection"]["winner"] is None, "failure with a winner")
                if "-30" in reject:
                    require(view["selection"]["witness"]["worst_slack_ps"] == "-30", view)
            return dict(rejected=result)

        bundle = dest / "work/out"
        image = bundle / "image.bit"
        decoded = readback(image, model, flags)
        key = str(dest.relative_to(self.out))
        raw = image.read_bytes()
        self.images[key] = raw
        if same_as:
            reference = self.images[same_as]
            expected = bytearray(reference)
            if different_bit is not None:
                byte, shift = divmod(different_bit, 8)
                expected[byte+1] ^= 1 << (7-shift if model == "rye" else shift)
            require(raw == expected, (key, raw.hex(), same_as, expected.hex()))
        report = json.loads((bundle / "report.json").read_text())
        pins = json.loads(files["pins.json"])
        require(report == json.loads(result) and report["implementation"] == "native"
                and report["seed"] == seed and report["board"] == "not_run"
                and report["pins"] == pins["pins"] and report["part"] == pins["part"]
                and report["package"] == pins["package"] and report["config"] == config,
                "report differs from request or receipt")
        device = tomllib.loads(files[SOURCE] if SOURCE in files else json.loads(files[PACK])["source"])
        cells = json.loads((bundle / "circuit.json").read_text())["cells"]
        slots = json.loads((bundle / "layout.json").read_text())["sites"]
        placed = {device["sites"][pos]["name"]: cell
                  for pos, cell in zip(slots, cells, strict=True)}
        require(len(placed) == len(cells), "physical collision")
        pad_sites = {s["pad"]: s["name"] for s in device["sites"] if "pad" in s}
        for port, pad in pins["pins"].items():
            require(placed[pad_sites[pad]]["name"] == port, (port, pad))
        view = self.command(dest / "explain", {"receipt": result},
                            "device", "inspect", "--report", "receipt")
        timing = report["timing_analysis"]["scenarios"]
        if model == "bramble":
            w, e = decoded["select"]
            logic = {"silver", "kite", "cinder" if w else "mica", "ivy" if e else "mica"}
            require({name for name, cell in placed.items() if cell["kind"] == "lut"} == logic,
                    "placed logic disagrees with image")
            require(all(placed[f"r{i}"]["kind"] == "dff" for i in range(7)), "missing FF")
            if opt:
                check_profile(report, view, opt, source, decoded, flags, placed)
        else:
            require(len(placed) == 12 and report["resources"]["dff"] == 2
                    and report["resources"]["lut"] == 2, report["resources"])
            require(timing["status"] == "incomplete" and
                    any("unconstrained" in str(r["missing"]) for r in
                        timing["corners"][device["revision"]]["checks"]), timing["status"])
        if not opt:
            require(view["selection"] is None, "implicit optimization policy")
        return dict(image=raw.hex(), decoded=decoded, timing=timing["status"],
                    resources=report["resources"], mapping=report["mapping"])


def check_profile(report, view, opt, source, decoded, flags, placed):
    info = report["optimization"]
    require((info["opt"], info["source"], info["revision"], info["available"]) ==
            (opt, source, "xumi-profile-v1", {"positions": 5}), "wrong policy or pool")
    grade = flags[flags.index("--grade")+1]
    period = int(flags[flags.index("--period")+1])
    feasible = sorted(options(grade, period, "--gap" in flags),
                      key=lambda c: rank(opt, c[2], c[3]))
    # Where both local and central are admissible, the mixed paths are dominated.
    frontier = [c for c in feasible if c[0] in ((0, 0), (1, 1))]
    for field, index in (("winner", 0), ("runner_up", 1)):
        entry = view["selection"][field]
        if index >= len(frontier):
            require(entry is None, f"spurious {field}")
            continue
        _, used, area, timing, _ = frontier[index]
        require(entry["occupied"]["positions"] == sum(used), (field, "occupation"))
        row = next(r for r in info["candidates"] if r["key"] == info[field])
        require(Fraction(row["area"]) == area and Fraction(row["timing"]) == timing,
                (field, row["area"], row["timing"], area, timing))
        score = rank(opt, area, timing)
        require(tuple(map(Fraction, row["score"])) ==
                (score if isinstance(score, tuple) else (score,)), (field, row["score"]))
    scenarios = report["timing_analysis"]["scenarios"]
    require(scenarios["status"] == "met", scenarios["status"])
    rows = scenarios["corners"]["single"]["checks"]
    for name, slack in zip(("r5", "r6"), decoded["slack_ps"]):
        checks = [Fraction(r["slack_ps"]) for r in rows if r["check"] == "setup"
                  and r["endpoint"] == placed[name]["name"]]
        require(min(checks) == slack, (name, checks, slack))
    require(all(not r["missing"] and Fraction(r["slack_ps"]) >= 0 for r in rows),
            "incomplete timing evidence")
