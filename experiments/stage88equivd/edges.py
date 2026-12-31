"""Exercise compact generated tables beside the unchanged session value API."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..evidence import read_bytes
from ..stage74.report import require
from ..stage88release import REV
from ..stage88stream.ram import TOP, ram_source
from . import HERE


def canonical(raw):
    # The serde_json pretty printer and Python agree here (integer and UTF-8 values).
    # Equality with re-encoding also catches duplicates that dict decoding discards.
    value = json.loads(raw)
    expected = json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    require(raw == expected.encode(), "non-canonical JSON bytes")
    return value


def fixture():
    ram = ram_source().decode().replace("depth D", "depth D init DATA")
    child = '层"\\路\t存.xdl'
    image = "data.hex"
    files = {"Top.xdl": TOP, child: ram, image: "01\n02\n03\n04\n05\n",
             "Edge.xdl": read_bytes(REV, "examples/clocks/both.xdl").decode(),
             "Big.xdl": ("module Big(in a:uint[1024], in b:uint[1024], out q:uint[2048])"
                         " { drive q=umul(a,b) }\n")}
    return child, image, files


def exercise(program, root):
    child, image, files = fixture()
    for name, text in files.items():
        (root / name).write_bytes(text.encode())
    args = ["Top.xdl", "--lib", child, "--image", "DATA=" + image]
    emit = ["--emit", "netmap"]
    output = root / "output"

    def invoke(*flags, stdin=b"", expect=None, stdout=subprocess.PIPE):
        result = subprocess.run([program, *flags], input=stdin, cwd=root, timeout=20,
                                stdout=stdout, stderr=subprocess.PIPE, env={"PATH": ""})
        if expect:
            require(result.returncode == 1 and not result.stdout and expect in result.stderr,
                    (flags, result.returncode, result.stderr))
            return result.stderr.decode()
        require(result.returncode == 0 and not result.stderr, (flags, result.stderr))
        return result.stdout

    maps, modes = [], {}
    for plain in (False, True):
        extra = ["--no-source-comments"] if plain else []
        raw = invoke(*args, *emit, *extra)
        tree = canonical(raw)
        require(set(tree["sources"]) == {"Top.xdl", child} and
                tree["options"]["source_comments"] is (not plain), "options")
        require(not invoke(*args, *emit, *extra, "-o", output.name)
                and output.read_bytes() == raw, "different file output")
        require(json.loads(invoke(*args, "--verify-map", output.name, *extra)) ==
                dict(ok=True, top="Top", verified=["map"]), "map verification")
        defs = tree["definitions"]
        table = defs[tree["paths"]["Top.reader"]]
        rows = {target: {k: len(v) for k, v in entries.items()}
                for target, entries in table["netlists"].items()}
        for fmt in ("gates", "rtlil"):
            require(defs["Top"]["netlists"][fmt] == dict(cells={}, wires={}) and
                    rows[fmt]["cells"] > 0 and rows[fmt]["wires"] > 0, fmt)
        words = table["memories"]["cells"]["gates"]["words"]
        require([w["name"] for w in words] == [f"xdl$cells${i}" for i in range(5)], "RAM words")
        gates = invoke(*args, "--emit", "gates", *extra)
        require(sha256(gates).hexdigest() == tree["outputs"]["gates"]["sha256"], "gate hash")
        lines = gates.decode().splitlines()
        for word in words:
            require(lines[word["line"] - 1].strip() == "wire width 8 \\" + word["name"],
                    "incorrect emitted word or line")
        modes["plain" if plain else "comments"] = dict(
            rows=rows, words=words, bytes=len(raw), sha256=sha256(raw).hexdigest())
        maps.append(tree)

    # Exercise both JSONL protocols on a repeated request after toggling comments.
    sessions = {}
    for mode in ("session", "session-v1"):
        v1 = mode == "session-v1"
        fields = (dict(version=1, top=args[0], libs=[child], images=dict(DATA=image),
                       emit=["netmap"]) if v1 else dict(emit="netmap"))
        requests = [dict(fields, no_source_comments=x) for x in (False, True, False)]
        lines = "".join(json.dumps(item)+"\n" for item in requests).encode()
        stdout = invoke(*([] if v1 else args), "--" + mode, stdin=lines)
        for reply, expected in zip(stdout.splitlines(), [*maps, maps[0]], strict=True):
            data = json.loads(reply)
            require(data["ok"] and data.get("artifacts", data)["netmap"] == expected, mode)
        sessions[mode] = sha256(stdout).hexdigest()

    errors = {}
    (root / "alias").hardlink_to(root / child)
    (root / "mirror").symlink_to(image)
    (root / "dangling").symlink_to("absent")
    require(Path("/dev/full").is_char_device(), "requires Linux /dev/full")
    for dest, error in ((args[0], b"overwrite input"), ("alias", b"overwrite input"),
                        ("mirror", b"overwrite input"), ("dangling", b"os error 17"),
                        (".", b"os error 21"), ("/dev/full", b"os error 28")):
        errors[dest] = invoke(*args, *emit, "-o", dest, expect=error)
    with open("/dev/full", "wb") as stream:
        errors["stdout"] = invoke(*args, *emit, expect=b"os error 28", stdout=stream)
    example = HERE.parents[1] / "examples/stage54bind"
    errors["device"] = invoke(example / "Bank.xdl", "--extension", example / "local",
                              "--device", "lab", *emit, expect=b"E_SELECT")
    require(not (root / "absent").exists() and (root / "dangling").is_symlink(), "created target")

    # The gate budget fails after word-level rendering succeeded. Do not truncate
    # the old output, create the requested file or send even a JSON prefix.
    require(b"cell $mul" in invoke("Big.xdl", "--emit", "rtlil"), "word control")
    original = output.read_bytes()
    for design, expected in (("Edge.xdl", b"dual-edge update"), ("Big.xdl", b"product expansion")):
        for dest in ("stdout", output.name, "new"):
            flags = [] if dest == "stdout" else ["-o", dest]
            errors[design + "/" + dest] = invoke(design, *emit, *flags, expect=expected)
            require(original == output.read_bytes() and not (root / "new").exists(), design)
    require(all((root / k).read_bytes() == v.encode() for k, v in files.items()), "input changed")
    require(not invoke(*args, *emit, "-o", output.name)
            and sha256(output.read_bytes()).hexdigest() == modes["comments"]["sha256"], "restore")
    return dict(modes=modes, sessions=sessions, errors=errors)


def check(program):
    with TemporaryDirectory() as tmp:
        return exercise(program.resolve(strict=True), Path(tmp))
