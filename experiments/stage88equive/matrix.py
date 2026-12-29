"""Cross independently predicted map and file errors with valid per-key trace edits."""
from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage74.report import require
from ..stage88equiv import FORMATS
from ..stage88equivd.edges import fixture

XOR = "module X(in a:uint[3], in b:uint[3], out q:uint[3]) { drive q = a ^ b }\n"
OUTPUTS = ["netmap", *FORMATS]


def inputs(case):
    if case == "X":
        return ["X.xdl"], {"X.xdl": XOR}
    require(case == "Top", "unexpected case")
    child, image, files = fixture()
    args = ["Top.xdl", "--lib", child, "--image", "DATA=" + image]
    return args, {name: files[name] for name in (args[0], child, image)}


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def reverse(node):
    if isinstance(node, list):
        return [reverse(value) for value in node]
    if isinstance(node, dict):
        return {key: reverse(value) for key, value in reversed(node.items())}
    return node


def altered(tree):
    """Change just one field or swap row names without changing their multiset."""
    definition = tree["definitions"]["X"]
    for target, tables in definition["netlists"].items():
        for table, entries in tables.items():
            for index, row in entries.items():
                for section in ("row", "source"):
                    obj = row if section == "row" else row["source"]
                    for key, value in obj.items():
                        if key == "source":
                            continue
                        obj[key] = value + ("_" if type(value) is str else 1)
                        yield f"{target}/{table}/{index}/{section}/{key}", encode(tree)
                        obj[key] = value
            for i, j in combinations(entries, 2):
                require(entries[i] != entries[j], "ineffective swap")
                entries[i], entries[j] = entries[j], entries[i]
                yield f"swap/{target}/{table}/{i}/{j}", encode(tree)
                entries[i], entries[j] = entries[j], entries[i]


def relocated(tree):
    owner = tree["paths"]["Top.reader"]
    for target in ("gates", "rtlil"):
        for table in ("cells", "wires"):
            units = deepcopy(tree["definitions"])
            rows = units[owner]["netlists"][target][table]
            other = units["Top"]["netlists"][target][table]
            require(rows and not other, "expected populated child and empty parent")
            key = sorted(rows)[-1]
            other[key] = rows.pop(key)
            yield f"relocate/{target}/{table}", encode(dict(tree, definitions=units))


def damage(fmt, text):
    # Exercise missing and added bytes, same-length edits and non-UTF-8 files.
    raw = text.encode()
    i = raw.index(b"\n") + 2
    if fmt == "gates":
        return raw[:i] + b"\xff" + raw[i+1:]
    if fmt == "rtlil":
        return raw[:-1]
    if fmt == "sv":
        return raw + b"\0"
    return raw[:i] + bytes([raw[i] ^ 1]) + raw[i+1:]


def first_error(fmt, text):
    expected, actual = text.encode(), damage(fmt, text)
    index = next((i for i in range(min(len(actual), len(expected)))
                  if actual[i] != expected[i]), min(len(expected), len(actual)))
    prefix = actual[:index]
    line = 1 + prefix.count(b"\n")
    column = index - prefix.rfind(b"\n")

    def byte(raw):
        return "EOF" if index == len(raw) else f"0x{raw[index]:02x}"

    return (f"{fmt}:{line}:{column}: E_STALE_RTL: {fmt} expected {byte(expected)}, "
            f"found {byte(actual)}\n")


def scenarios(case, files):
    tree = json.loads(files["netmap"])
    require(tree["top"] == case and list(sorted(FORMATS)) == FORMATS, "wrong selection")
    stale = (f"{case}.xdl:1:8: E_STALE_MAP: RTL map mismatch in definitions for {case} "
             f"(end column {8 + len(case)})\n")
    reordered = encode(reverse(tree))
    require(reordered != encode(tree) and json.loads(reordered) == tree, "ineffective reorder")
    yield "reverse", reordered, [], FORMATS, ""
    edits = altered(tree) if case == "X" else relocated(tree)
    for label, saved in edits:
        for kind, damaged in (("valid", []), ("damaged", FORMATS)):
            yield f"{label}/{kind}", saved, damaged, FORMATS[::-1], stale
    require(tree == json.loads(files["netmap"]), "mutations leaked between cases")
    if case == "X":
        for size in range(1, len(FORMATS)+1):
            for damaged in combinations(FORMATS, size):
                error = first_error(min(damaged), files[min(damaged)])
                for order, targets in (("forward", FORMATS), ("reverse", FORMATS[::-1])):
                    yield "files/" + "+".join(damaged) + "/" + order, reordered, list(damaged), targets, error
        yield ("syntax", "!", FORMATS, FORMATS, "netmap: E_STALE_MAP: invalid JSON: "
               "expected value at line 1 column 1\n")


def receipt(top):
    return encode(dict(ok=True, top=top, verified=["map", *FORMATS])) + "\n"


def check_error(case, cmd, error, answer):
    code, out, err = answer
    require(type(code) is int and (code, out, err) ==
            ((1, "", error) if error else (0, receipt(case), "")), (case, cmd, answer))


def matrix(case, files, invoke):
    hashes = {k: sha256(v.encode()).hexdigest() for k, v in files.items()}
    require(set(hashes) == set(OUTPUTS), "missing output")
    tree = json.loads(files["netmap"])
    for fmt in FORMATS:
        require(hashes[fmt] == tree["outputs"][fmt]["sha256"], f"{fmt} hash")
    result = {}
    for label, saved, damaged, targets, error in scenarios(case, files):
        require(label not in result, label)
        answers = []
        for phase in ("before", "edit", "restored"):
            edit = phase == "edit"
            answer = invoke(label, phase, saved if edit else files["netmap"],
                            damaged if edit else [], targets)
            check_error(case, label, error if edit else "", answer)
            answers.append(answer)
        result[label] = dict(mapping=sha256(saved.encode()).hexdigest(),
                             damaged=damaged, targets=targets, replies=answers)
    return result


def run_case(exe, folder, case):
    args, sources = inputs(case)
    for key, text in sources.items():
        (folder / key).write_bytes(text.encode())

    def run(*flags):
        proc = subprocess.run([exe, *args, *flags], cwd=folder, env={"PATH": ""},
                              capture_output=True, timeout=20)
        return [proc.returncode, proc.stdout.decode(), proc.stderr.decode()]

    files = {}
    for name in OUTPUTS:
        code, out, err = run("--emit", name)
        require(code == 0 and out and not err, (name, code, err))
        files[name] = out

    def invoke(label, phase, saved, damaged, targets):
        (folder / "netmap").write_bytes(saved.encode())
        for fmt in FORMATS:
            content = damage(fmt, files[fmt]) if fmt in damaged else files[fmt].encode()
            (folder / fmt).write_bytes(content)
        opts = [flag for fmt in targets for flag in ("--verify-" + fmt, fmt)]
        return run("--verify-map", "netmap", *opts)

    rows = matrix(case, files, invoke)
    require(all((folder / k).read_bytes() == v.encode() for k, v in (sources | files).items()),
            "source or artifact changed")
    return dict(files=files, rows=rows)


def collect(programs, work):
    cases = {}
    for case in ("X", "Top"):
        for key, exe in programs.items():
            with TemporaryDirectory(dir=work) as tmp:
                current = run_case(exe, Path(tmp), case)
            require(cases.setdefault(case, current) == current, f"{key} {case} mismatch")
    return cases
