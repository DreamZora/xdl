"""Exercise cold builds, content reuse, exact rollback and failures in private copies."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.project import ProjectError, build, digest, encoded

from ..stage39b.shared import require
from . import Choice, config, hexdigest
from .project import check, select


def snapshot(path, result):
    files = {p.name: digest(p) for p in path.iterdir()}
    require(files[result["file"]] == result["output_sha256"] and
            files["xumi.lock"] == result["lock"] and files["selection.json"] == hexdigest(encoded(result)),
            "published files do not match the selected project")
    return dict(directory=hexdigest(encoded(files)), key=result["key"], lock=result["lock"],
                trace=result["trace"]["sha256"], compiler=result["compiler_sha256"],
                output=result["output_sha256"], status=result["device"]["status"])


def expect_error(code, action):
    try:
        action()
    except ProjectError as err:
        require(err.code == code, err)
        return err.code
    except ValueError as err:
        require(code in str(err), err)
        return code
    raise ValueError(f"missing {code}")


def faults(root, catalog, programs, refs, cache):
    base = Choice(256, "forward_il", "original", "hx1k")
    changes = dict(target=replace(base, target="ecp5"),
                   image=replace(base, image="edited"),
                   flag=replace(base, variant="default_il"))
    compiler = programs["word"]
    current = root / "current"
    original, _ = select(catalog, base, compiler, current, cache)
    failed = {}
    for label, change in changes.items():
        peer = root / label
        select(catalog, change, programs[config(change.variant)[0]], peer, cache)
        name = {"target": "device.toml", "flag": "toolchain.toml", "image": "data.hex"}[label]
        file = current / name
        good = file.read_bytes()
        file.write_bytes((peer / name).read_bytes())
        failed[label] = expect_error("E_LOCK", lambda: build(
            current / "xumi.toml", compiler, cache=cache, locked=True))
        file.write_bytes(good)
        require(snapshot(current, original) == refs[base.name], "lock not restored")

    invalid = root / "failed"
    failed["compiler"] = expect_error("compiler_sha256", lambda: select(
        catalog, base, programs["default"], invalid, cache))
    require(not invalid.exists(), "wrong compiler published output")

    def cache_file(choice):
        return cache / (refs[choice.name]["key"] + ".json")

    entry = cache_file(base)
    saved = entry.read_bytes()
    for label, change in changes.items():
        entry.write_bytes(cache_file(change).read_bytes())
        failed["cache_" + label] = expect_error("E_CACHE", lambda: select(
            catalog, base, compiler, invalid, cache))
        require(not invalid.exists(), "bad cache published output")
    entry.write_bytes(saved)
    result, state = select(catalog, base, compiler, invalid, cache)
    require(state == "reused" and snapshot(invalid, result) == refs[base.name],
            "damaged cache was not recoverable")
    return failed


def switching(catalog, programs, cache, output):
    """Populate each key once. Return after changing exactly one choice at a time."""
    refs = {}
    steps = []

    def visit(choice):
        compiler = programs[config(choice.variant)[0]]
        with TemporaryDirectory(dir=output) as tmp:
            work = Path(tmp) / "selected"
            result, state = select(catalog, choice, compiler, work, cache)
            record = snapshot(work, result)
            steps.append((choice.name, state))
            if choice.name in refs:
                require(state == "reused" and refs[choice.name] == record, "unexpected rollback")
            else:
                clean = Path(tmp) / "clean"
                separate, status = select(catalog, choice, compiler, clean)
                require(state == status == "rebuilt" and snapshot(clean, separate) == record,
                        "cold and cached projects differ")
                refs[choice.name] = record

    for depth in (8, 256):
        base = Choice(depth, "default_sv", "original", "hx1k")
        visit(base)
        for change in (replace(base, target="ecp5"), replace(base, variant="default_il"),
                       replace(base, variant="forward_sv"), replace(base, variant="manual_sv"),
                       replace(base, image="edited")):
            visit(change)
            visit(base)
        il = replace(base, variant="default_il")
        visit(il)
        visit(replace(il, variant="forward_il"))
        visit(il)
    for choice in catalog.cases:
        if choice.name not in refs:
            visit(choice)
    for choice in reversed(catalog.cases):
        visit(choice)
    for field in ("directory", "key", "lock"):
        require(len({r[field] for r in refs.values()}) == len(refs), f"duplicate {field}")
    with TemporaryDirectory(dir=output) as tmp:
        errors = faults(Path(tmp), catalog, programs, refs, cache)
    return dict(cases=refs, steps=steps, errors=errors)


def delivery(catalog, programs, output):
    """Swap only the selected netlist. Project inputs and lock stay current."""

    cases = {}
    for variant in ("forward_sv", "forward_il"):
        compiler = programs[config(variant)[0]]
        choice = Choice(256, variant, "edited", "hx1k")
        with TemporaryDirectory(dir=output) as tmp:
            fresh, stale = Path(tmp) / "fresh", Path(tmp) / "stale"
            select(catalog, replace(choice, image="original"), compiler, stale)
            result, _ = select(catalog, choice, compiler, fresh)
            file = fresh / result["file"]
            clean = file.read_bytes()
            file.write_bytes((stale / file.name).read_bytes())
            require(clean != file.read_bytes(), "inactive image change")
            before = digest(file)
            root = build(fresh / "xumi.toml", compiler, locked=True)
            require(root.report["units"]["@root"]["traces"]["readback"] == result["trace"],
                    "unchanged input project failed")
            reason = expect_error(f"different file: {file.name}",
                                  lambda: check(catalog, choice, compiler, fresh))
            require(before == digest(file), "check modified the supplied netlist")
            file.write_bytes(clean)
            restored, state = check(catalog, choice, compiler, fresh)
            require(restored == result and state == "rebuilt", "wrong restored delivery")
            cases[choice.name] = dict(actual=before, expected=digest(file), diagnostic=reason,
                                      inputs=root.report["status"], restored=state)
    return cases
