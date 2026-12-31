"""Host-side oracle and isolation harness for the two native generators."""
import argparse
import json
from pathlib import Path
import re
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.expand import expand
from xumi_tools.topology import Layout, RuntimeIndex, origin, pack
from ..stage39c import require
from ..stage47a.oracle import CONFIGS, trace

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "stage47a"


def isolated(binary, source, output):
    prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv"]
    headers = subprocess.check_output(["readelf", "-Wl", binary], text=True)
    if "INTERP" in headers:
        libs = Path("/lib/x86_64-linux-gnu")
        for file in ["libc.so.6", "libm.so.6", "libgcc_s.so.1", "ld-linux-x86-64.so.2"]:
            folder = Path("/lib64") if file.startswith("ld-") else libs
            prefix.extend(["--ro-bind", (libs/file).resolve(strict=True), folder/file])
    prefix.extend(["--ro-bind", binary, "/xumi", "--ro-bind", source, "/in",
                   "--bind", output, "/out", "--chdir", "/in", "/xumi"])

    def run(*args, data="", error=None):
        result = subprocess.run([*prefix, *args], input=data, capture_output=True,
                                text=True, timeout=60)
        if error:
            require(result.returncode == 1 and not result.stdout and error in result.stderr,
                    (args, error, result.returncode, result.stderr[:500]))
            return result.stderr
        require(not result.returncode and result.stdout and not result.stderr,
                (args, result.returncode, result.stderr[:500]))
        return result.stdout

    return run


def replay(run, args, rows):
    vectors = "".join(json.dumps(row)+"\n" for row in rows)
    result = run(*args, "--sim", "-", data=vectors)
    lines = list(map(json.loads, result.splitlines()))
    require(lines.pop() == dict(engine="interpreter", checked=len(rows), samples=len(rows), status="ok"),
            f"{args}: incomplete replay")
    for i, (line, row) in enumerate(zip(lines, rows, strict=True), 1):
        require(line == dict(sample=i, before=row.get("before"), after=row["expect"]),
                (args, i, line, row))
    return len(rows)


def templates(run, source, output):
    report = {}
    for top, configs in CONFIGS.items():
        name = top+".xum"
        template = name+".in"
        dest = "/out/"+name
        samples = []
        for i, params in enumerate(configs):
            libs = []
            if top == "Deskew":
                libs = ["--library", "std.queues=std/queues.xum"] if i else ["--library-root", "."]
            bindings = [arg for key, value in params.items() for arg in ("-P", f"{key}={value}")]
            args = ["expand", template, "-o", dest, "--compile", *bindings, *libs]
            built = json.loads(run(*args))
            # The legacy implementation is a read-only oracle on the host.
            old = expand(source/template, params, root=source)
            require((output/name).read_bytes() == old.text.encode(), (top, params, "Xumi"))
            require((output/(name+".json")).read_bytes() == old.sidecar(name).encode(),
                    (top, params, "sidecar"))
            require(built == dict(file=dest, parameters=params, lines=len(old.spans),
                                  checked=False, compiled=True), built)
            require(json.loads(run(*args, "--check")) == (built | dict(checked=True)), "check")
            spot = next(row for row in old.spans if row["coordinate"])
            require(json.loads(run("topology", dest, str(spot["start"]))) == spot, spot)
            _, rows, _, _ = trace(top, params)
            samples.append(replay(run, [dest, *libs], rows))
        report[top] = samples
    return report


def ring(run, source, output):
    args = ["expand", "Ring.xum.in", "-o", "/out/Ring.xum", "--lib", "Invert.xum"]
    run(*args)
    loop = run(*args, "-P", "CLOSE=1", error="E_COMB_LOOP")
    sites = re.findall(r"Ring.xum.in:(\d+) \[i=(\d+)\] \(generated line (\d+)\)", loop)
    require(sorted(tuple(map(int, site)) for site in sites) == [(9, 0, 2), (12, 1, 3), (12, 2, 4)], loop)
    run(*args, "-P", "N=4097", error="Ring.xum.in:4: E_QUOTA")
    run(*args, "-P", "N=4", "--check", error="E_STALE")
    run(*args[:4], "--compile", error="Ring.xum.in:")
    run("expand", "absent.in", "-o", "/out/Ring.xum", error="absent.in: E_IO")
    run(*args, "--check")
    template = source/"Ring.xum.in"
    original = template.read_text()
    template.write_text(original.replace("i[-1]", "i[+1]"))
    run(*args, error="Ring.xum.in:12: E_INDEX")
    run("topology", "/out/Ring.xum", "3", error="E_STALE")
    template.write_text(original)
    path = output/"Ring.xum.json"
    stale = json.loads(path.read_text())
    stale["spans"][2]["coordinate"] = [0]
    path.write_text(json.dumps(stale))
    run("topology", "/out/Ring.xum", "3", error="E_STALE")
    run(*args, "--check", error="E_STALE")
    run(*args)
    run(*args, "--check")
    rows = [dict(inputs=dict(data=x), expect=dict(result=1-x)) for x in (0, 1)]
    return replay(run, ["/out/Ring.xum", "--lib", "Invert.xum"], rows)


def window(run, source, output):
    dest = "/out/window.xum"
    args = ["topology", "generate", "window.toml", "-o", dest, "--compile"]
    run(*args)
    path = output/"window.xum"
    point = json.loads(run("topology", dest, "8"))
    require(point == origin(path, 8, root=source) == dict(template="window.toml", line=21,
            start=5, end=9, role="read", coordinate=[0]), point)
    shape = Layout((3, 2), width=4, offset=1)
    index = RuntimeIndex("col", 2)
    cells = [shape.at("pixels", 0, j) for j in range(3)]
    transpose = pack(shape.at("pixels", r, c) for c in range(3) for r in range(2) if c < 3-r)
    text = path.read_text()
    for expression in (transpose, index.valid(3), index.select(cells, default="0", indent=8)):
        require(expression in text, expression)
    plan = source/"window.toml"
    original = plan.read_text()
    for old, new, code in [(", default = \"0\"", "", "E_DEFAULT"), ("[0,2]", "[1,2]", "E_INDEX")]:
        plan.write_text(original.replace(old, new))
        run(*args, error=code)
    plan.write_text(original)
    run(*args, "--check")
    # Check each bit independently against a handwritten bit permutation, not
    # against the same layout formulas as the generator or the legacy tools.
    rows = []
    for bit in range(21):
        pos = [1, 9, 17, 5, 13][(bit-1)//4] if bit else None
        expected = (1 << (pos-1 + (bit-1) % 4)) if bit else 0
        for col in range(4):
            selected = ((1 << bit) >> (1+4*col)) & 15 if col < 3 else 0
            rows.append(dict(inputs=dict(pixels=1 << bit, col=col),
                             expect=dict(valid=int(col < 3), selected=selected, transposed=expected)))
    return replay(run, [dest], rows)


def check(binary):
    with TemporaryDirectory() as tmp:
        source, output = Path(tmp)/"input", Path(tmp)/"output"
        output.mkdir()
        (source/"std").mkdir(parents=True)
        for name in ["Morph.xum.in", "Deskew.xum.in", "Ring.xum.in", "Invert.xum"]:
            copyfile(OLD/name, source/name)
        index = HERE.parent/"stdlib/std/queues.xum"
        for name in [index.name, *re.findall(r'from "([^"]+)"', index.read_text())]:
            copyfile(index.parent/name, source/"std"/name)
        copyfile(HERE/"window.toml", source/"window.toml")
        run = isolated(binary, source, output)
        return templates(run, source, output) | {
            "ring_after_recovery": ring(run, source, output),
            "window": window(run, source, output),
        }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    print(json.dumps(check(cli.parse_args().compiler.resolve(strict=True))))
