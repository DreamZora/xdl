"""Exercise the existing project lock entry point separately from V1 reuse."""
from xumi_tools.coverage import require
from xumi_tools.project import build, digest
from ..stage86accept.replay import reject
from . import CELL, fingerprint, snapshot, write
from .cases import CHANGES


def exercise(exe, root, cache, outputs, issues):
    manifest, lock = root / "xdl.toml", root / "xdl.lock"

    def accept(mode, state, publish=False):
        warm = build(manifest, exe, cache=cache, locked=not publish, write_lock=publish)
        fresh = build(manifest, exe, locked=True)
        for result, want in ((warm, state), (fresh, "rebuilt")):
            unit = result.report["units"]["@root"]
            require(unit.pop("state") == want, ("project cache", mode))
            require(unit["traces"]["smoke"]["sha256"] == outputs[mode]["trace"], "project trace")
        require(warm == fresh and all(fingerprint(v) == outputs[mode]["artifacts"][k]
                                       for k, v in warm.artifacts.items()), ("project output", mode))
        return digest(lock)

    write(root, snapshot({}))
    base = accept("base", "rebuilt", publish=True)
    original = lock.read_bytes()
    records = {"base": base}
    for key, field in (("leaf", ["imports", CELL, "sha256"]), ("image", ["images", "CODE", "sha256"])):
        def wrong_version():
            # Both cache-enabled and clean builds are checked, including lock bytes on failure.
            detail = reject(exe, root, cache, "E_LOCK")
            require(detail["changed"] == field, ("wrong stale input", detail))
            return detail["actual"], detail["expected"]

        write(root, snapshot(CHANGES[key]))
        old, new = wrong_version()
        mismatch = reject(exe, root, cache, "E_MISMATCH", update=True)
        require(mismatch["diagnostic"] == issues[key], ("lock publication missed error", key))
        write(root, snapshot(CHANGES[key], key))
        require(old == base and new != old and accept(key, "rebuilt", publish=True) == new
                and accept(key, "reused") == new, ("lock update", key))
        write(root, snapshot({}))
        require(wrong_version() == (new, old), "missing reverse lock rejection")
        lock.write_bytes(original)
        require(accept("base", "reused") == old, ("failed rollback", key))
        records[key] = dict(changed=field, lock=new, forward="E_LOCK", update_error="E_MISMATCH",
                            reverse="E_LOCK", restored=old)
    return records
