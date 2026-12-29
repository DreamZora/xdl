"""Exercise isolated changes and observe the first divergence before restoring files."""
from contextlib import contextmanager

from ...stage7a.runner import invoke
from ...stage8b.simulation.trace import compare, stimuli
from .project import build, simulate


@contextmanager
def replace(path, original, replacement, count=1):
    text = path.read_text()
    if text.count(original) != count:
        raise ValueError(f"unexpected edit site for {original} in {path}")
    path.write_text(text.replace(original, replacement))
    try:
        yield text[:text.index(original)].count("\n") + 1
    finally:
        path.write_text(text)


def rejected(work, args, code, marker, *options):
    result = invoke(work, args, *options)
    if (result.returncode != 1 or result.stdout or code + ":" not in result.stderr or
            marker not in result.stderr):
        raise ValueError(f"expected {code} for {marker}, got {result.stderr}")
    return result.stderr.strip()


def events(work, args, case):
    """Check unknown bits explicitly. An absent write is not a write of zero."""
    masks = {name: (1 << w) - 1 for name, w in case.ports.outputs.items()}

    def known(values):
        return None if values is None else {name: dict(value=v, known=masks[name])
                                            for name, v in values.items()}

    rows = [dict(inputs=i, after=known(a), before=known(b)) for i, a, b in case.rows]
    (work / "events.jsonl").write_text(stimuli(rows))
    output = build(work, args, "--events", "events.jsonl", "--known-bits")
    return compare(rows, case.ports.outputs, output)


def failures(work, args, job, case):
    if events(work, args, case):
        raise ValueError("baseline event replay failed")
    original = "let a[r] = slice(values, r * 8 + 7, r * 8)"
    swapped = """if r < 2 {
                let a[r] = slice(values, (1 - r) * 8 + 7, (1 - r) * 8)
            } else {
                let a[r] = slice(values, r * 8 + 7, r * 8)
            }"""
    faults = [
        ("swap_activations", "grid/tensor/column.xdl", original, swapped, "partial"),
        ("skip_last", "engine.xdl", "put = take,", "put = take & !final_word,", "read_data"),
        ("early_done", "engine.xdl", "(final_word & take)", "final_word", "finished"),
    ]
    records = {}
    for name, source, old, new, signal in faults:
        with replace(work / source, old, new) as line:
            diff = events(work, args, case)
            if not diff or diff[2] != signal:
                raise ValueError(f"{name}: unexpected first difference {diff}")
            sample, phase, pin, want, got = diff
            inputs, _, before = case.rows[sample - 1]
            if name == "skip_last":
                if inputs["scan"] != job.depth - 1 or set(got) != {"x"}:
                    raise ValueError(f"unexpected contents at final address: {got}")
            if name == "early_done" and (not before["last"] or inputs["ready_out"]):
                raise ValueError("expected a stalled final delivery")
            offset = next(i for i, (x, y) in enumerate(zip(want[::-1], got[::-1])) if x != y)
            records[name] = dict(source=source, line=line, sample=sample, phase=phase, pin=pin,
                                 bit=offset, expected=want[-1-offset], actual=got[-1-offset],
                                 scan=inputs["scan"])
    return records


def edits(work, args, job, case, paths):
    stats = {}
    missing = args.index("spill")
    stats["missing_root"] = rejected(work, args[:missing - 1] + args[missing + 1:],
                                     "E_IMPORT", "tensor.results", "--emit", "ir")
    invalid = [f"X={job.params['X'] + 1}" if opt.startswith("X=") else opt for opt in args]
    stats["extra_tile"] = rejected(work, invalid, "E_CONSTRAINT", "X - 1", "--emit", "ir")

    # a*b = u(a)*u(b) - 256*(sign(a)*u(b)+sign(b)*u(a)) modulo 65536.
    alternative = """let zero: uint[8] = 0
    let left = bit_at(a, 7) ? b : zero
    let right = bit_at(b, 7) ? a : zero
    let pair = umul(a, b) -% cat(left +% right, zero)"""
    with replace(work / "grid/tensor/product.xdl", "let pair = smul(a, b)", alternative):
        stats["local_substitution"] = simulate(work, args, job, case)["samples"]
        if build(work, args, "--emit", "sv") == (work / paths["sv"]).read_text():
            raise ValueError("the edited product did not reach RTL")
        stats["stale_leaf"] = rejected(work, args, "E_STALE_MAP", "product.xdl",
                                       "--verify-map", paths["netmap"])

    with replace(work / "spill/tensor/image.xdl", "row_data", "stripe", count=2):
        stats["unmigrated_port"] = rejected(work, args, "E_PORT", "row_data", "--emit", "ir")
        with replace(work / "engine.xdl", "row_data", "stripe"):
            stats["renamed_port"] = simulate(work, args, job, case)["samples"]
            if ".stripe(" not in build(work, args, "--emit", "sv"):
                raise ValueError("renamed port missing in RTL")
            stats["stale_interface"] = rejected(work, args, "E_STALE_MAP", "engine.xdl",
                                                "--verify-map", paths["netmap"])
    stats["faults"] = failures(work, args, job, case)
    for target, path in paths.items():
        if build(work, args, "--emit", target) != (work / path).read_text():
            raise ValueError(f"restored {target} differs")
    stats["rollback"] = simulate(work, args, job, case)["samples"]
    return stats
