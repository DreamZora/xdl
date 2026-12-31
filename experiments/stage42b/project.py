"""Attach measured evidence to one explicit selection. No implicit fallback."""
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.project import build, digest, encoded, resolve

from ..stage39b.shared import require
from ..stage39cost.__main__ import command
from ..stage42paths.audit import validate
from . import Choice, hexdigest, inputs


MANIFEST = b'''version = 1
top = "Ram"
source = "Ram.xum"

[images]
DATA = "data.hex"

[tests]
readback = "checks.jsonl"

[target]
device = "device.toml"
primitive = "primitive.toml"
toolchain = "toolchain.toml"
'''


def package(role, name, **fields):
    header = f'schema = 1\nkind = "{role}"\nname = "{name}"\nversion = "1.0.0"\n'
    if role == "toolchain":
        header += '\n[files]\nmeasurement = "measurement.json"\n'
    config = "".join(f"{key} = {json.dumps(value)}\n" for key, value in fields.items())
    return (header + "\n[config]\n" + config).encode()


class Catalog:
    """Load a trusted local measurement archive, keyed by explicit dimensions."""

    def __init__(self, path):
        data = path.read_bytes()
        self.sha256 = hexdigest(data)
        raw = json.loads(data)
        validate(raw)
        self.tools = raw["tools"]
        self.cases = {}
        for case in raw["cases"]:
            for target, result in case["targets"].items():
                choice = Choice(case["depth"], case["variant"], case["image"], target)
                require(choice not in self.cases, "ambiguous target evidence")
                self.cases[choice] = ({k: v for k, v in case.items() if k != "targets"}, result)

    def identify(self, choice, compiler_sha256):
        require(choice in self.cases, f"no matching target evidence for {choice.name}")
        context, result = self.cases[choice]
        files, trace, identity = inputs(choice)
        identity.update(compiler_sha256=compiler_sha256)
        for key, value in identity.items():
            require(context[key] == value, f"{choice.name} differs at {key}")
        # Pin only the selected toolchain and measurement. An unrelated target
        # changing elsewhere in the archive must not invalidate this project.
        tools = self.tools["ecp5" if choice.target == "ecp5_nobram" else choice.target]
        require(tools["command"][-2:] == ["--freq", "25"], "unconstrained device clock")
        if result["status"] != "over_capacity":
            require(len(result["sink_ps"]) == 16, "incomplete downstream timing")
        if result["status"] == "passed":
            require(result["model"] == "digital" and result["placement"] == "routed" and
                    result["trace_sha256"] == context["trace_sha256"], "incomplete digital evidence")
        measurement = dict(tools=tools, input=context, target=choice.target, result=result)
        files.update({
            "xumi.toml": MANIFEST,
            "device.toml": package("device", choice.target, placement=result["placement"]),
            "primitive.toml": package("primitive", "memory", model=result["model"]),
            "toolchain.toml": package("toolchain", choice.variant, emit=choice.emit,
                                      compiler_sha256=identity["compiler_sha256"]),
            "measurement.json": encoded(measurement),
        })
        return files, trace, measurement


def select(catalog, choice, compiler, output, cache=None):
    """Stage a new directory and publish only after the emitted bytes match the measurement."""
    compiler = compiler.resolve(strict=True)
    require(not output.exists(), f"use a new output directory: {output}")
    if cache:
        require(not cache.resolve().is_relative_to(output.resolve()), "cache inside output")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp) / "project"
        work.mkdir()
        files, trace, evidence = catalog.identify(choice, digest(compiler))
        for name, contents in files.items():
            (work / name).write_bytes(contents)
        manifest = work / "xumi.toml"
        built = build(manifest, compiler, cache=cache, write_lock=True)
        resolve(manifest).verify_lock()
        unit = built.report["units"]["@root"]
        require(unit["traces"] == {"readback": trace}, "incorrect cached trace")
        # Common project artifacts omit RTLIL. Always generate the selected file
        # via the actual CLI, even on a cache hit. SV has a second in-project copy.
        data, _ = command(work, compiler, "Ram.xum", "--image", "DATA=data.hex", "--emit", choice.emit)
        require(digest(compiler) == built.report["compiler_sha256"] == evidence["input"]["compiler_sha256"],
                "changed compiler")
        require(hexdigest(data) == evidence["input"]["output_sha256"], "incorrect selected output")
        if choice.emit == "sv":
            require(data == built.artifacts["sv"].encode(), "project and CLI outputs differ")
        filename = "ram.sv" if choice.emit == "sv" else "ram.il"
        (work / filename).write_bytes(data)
        summary = dict(choice=asdict(choice), emit=choice.emit, file=filename,
                       archive_sha256=catalog.sha256,
                       compiler_sha256=built.report["compiler_sha256"], artifacts=unit["sha256"],
                       trace=trace, key=unit["key"], lock=digest(work / "xumi.lock"),
                       output_sha256=hexdigest(data), measurement_sha256=digest(work / "measurement.json"),
                       device=evidence["result"])
        (work / "selection.json").write_bytes(encoded(summary))
        work.rename(output)
    return summary, unit["state"]


def compare_files(project, rebuilt):
    """The ordinary input lock alone cannot detect a swapped output file."""
    expected = {p.name for p in rebuilt.iterdir()}
    require(expected == {p.name for p in project.iterdir()}, "different project file set")
    for name in sorted(expected):
        actual = project / name
        require(not actual.is_symlink() and actual.is_file() and
                actual.read_bytes() == (rebuilt / name).read_bytes(), f"different file: {name}")


def check(catalog, choice, compiler, project):
    """Rebuild from the caller's choices without running code from the supplied directory."""
    with TemporaryDirectory() as tmp:
        rebuilt = Path(tmp) / "fresh"
        summary, state = select(catalog, choice, compiler, rebuilt)
        compare_files(project, rebuilt)
    return summary, state
