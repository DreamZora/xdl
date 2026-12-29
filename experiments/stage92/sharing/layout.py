"""Prepare separate handwritten and generated trees with equal compiler paths."""
from hashlib import sha256
import json
from pathlib import Path
import shutil

from experiments.stage91.composition import FIXTURE, TOP, STAGE, REG
from xdl_tools.expand.__main__ import build

from . import HERE

BAND = "blocks/demo/Band.xdl"
WINDOW = "blocks/demo/Window.xdl"
TEMPLATES = {
    "pipe": {REG: ["word", "choose"], STAGE: ["word", "link", "choose"], TOP: ["link"]},
    "monitor": {BAND: ["range"], WINDOW: ["range"]},
}
ROOTS = {"pipe": ["blocks", "storage"], "monitor": ["blocks"]}
EDIT = {
    "word": ("valid:bit, data:uint[W]", "data:uint[W], valid:bit"),
    "link": ("out data:uint[W], out valid:bit", "out valid:bit, out data:uint[W]"),
    "range": ("x<upper", "x<=upper"),
}
CHOOSE = "    fn choose(enable:bit, fresh:Word, old:Word) -> Word { return enable ? fresh : old }\n"


def same(left, right, label):
    if left != right:
        raise ValueError(f"{label}: {str(left)[:270]} != {str(right)[:270]}")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def shared(key):
    return f"decls/demo/{key}.xdld"


def prepare(root, suite, automatic):
    if suite == "pipe":
        shutil.copytree(FIXTURE, root)
        # Preserve all accepted words, including invalid payload bits. Isolate
        # the register input while the same enable holds the register closed.
        stage = root / STAGE
        text = stage.read_text().replace("    sync rising", CHOOSE + "    sync rising")
        stage.write_text(text.replace("d=Word(valid=a.valid,data=a.data))",
                                      "d=choose(b.ready,Word(valid=a.valid,data=a.data),"
                                      "Word(valid=0,data=0)))"))
    else:
        (root / BAND).parent.mkdir(parents=True)
        for path in (BAND, WINDOW, "blocks/demo/devices.xdl", "Monitor.xdl"):
            shutil.copyfile(HERE / "monitor" / Path(path).name, root / path)
    if automatic:
        shutil.copytree(HERE / "decls", root / "decls")
        for output in TEMPLATES[suite]:
            (root / output).unlink()
            shutil.copyfile(HERE / suite / (Path(output).name + ".in"), root / (output + ".in"))


def render(root, suite, compiler, output, check=False):
    directories = [root / p for p in ("decls", *ROOTS[suite])]
    build(root / (output + ".in"), root / output, {}, root=root, compiler=compiler,
          library_roots=directories, check=check)


def verify_map(root, suite, output):
    mapping = json.loads((root / (output + ".json")).read_text())
    keys = TEMPLATES[suite][output]
    same(mapping["sha256"], digest(root / output), output)
    same(mapping["root_template"], output + ".in", output)
    files = [output + ".in", *map(shared, keys)]
    same(mapping["templates"], {path: digest(root / path) for path in files}, "input digests")
    same([row["key"] for row in mapping["declarations"]], ["demo." + key for key in keys], output)
    callsites = {item["source"]: item["line"] for item in mapping["declarations"]}
    for item, key in zip(mapping["declarations"], keys):
        params = [] if key == "choose" else ["W"]
        same((item["source"], item["parameters"]), (shared(key), params), key)
        directive = (root / (output + ".in")).read_text().splitlines()[item["line"] - 1]
        same(directive.strip(), "#use demo." + key + ("[W]" if params else ""), "directive")
    lines = (root / output).read_text().splitlines()
    same(len(mapping["spans"]), len(lines), "map length")
    seen = set()
    for i, (line, span) in enumerate(zip(lines, mapping["spans"]), 1):
        same((span["start"], span["end"]), (i, i), "generated line")
        origin = span["template"]
        same(span.get("use"), callsites.get(origin), "including template line")
        seen.add(origin)
        same(line, (root / origin).read_text().splitlines()[span["line"] - 1], origin)
    same(seen, set(files), "mapped inputs")
    return digest(root / (output + ".json"))


def regenerate(automatic, hand, suite, compiler):
    result = {}
    for name in TEMPLATES[suite]:
        render(automatic, suite, compiler, name)
        render(automatic, suite, compiler, name, check=True)
        same((automatic / name).read_bytes(), (hand / name).read_bytes(), name)
        result[name] = verify_map(automatic, suite, name)
    return result


def replace(file, before, after):
    text = file.read_text()
    same(text.count(before), 1, str(file))
    file.write_text(text.replace(before, after))


def change(automatic, hand, suite, compiler, key, restore=False):
    old, new = EDIT[key]
    if restore:
        old, new = new, old
    replace(automatic / shared(key), old, new)
    stale = []
    for name, uses in TEMPLATES[suite].items():
        if key in uses:
            replace(hand / name, old, new)
        try:
            render(automatic, suite, compiler, name, check=True)
        except ValueError as error:
            if "E_STALE" not in str(error):
                raise
            stale.append(name)
    same(stale, [name for name, uses in TEMPLATES[suite].items() if key in uses], key)
    return stale, regenerate(automatic, hand, suite, compiler)
