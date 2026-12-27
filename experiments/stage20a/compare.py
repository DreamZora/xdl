"""Compare declared dependencies, externally visible behavior and exact hardware text."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage17 import SAMPLES, TARGETS
from .bench import ARCHIVE, AUDIO, fixture, install, migrate, observe, require
from .edits import exercise
from .syntax import PROTOTYPES, cost


def compare(top, old, native=None, full=False):
    with TemporaryDirectory(prefix="xdl-20-") as tmp:
        base = Path(tmp)
        entry, files, keys, case, vectors = fixture(base, top)
        metrics, reference = {}, None
        result = {"entry": str(entry), "files": len(files), "styles": metrics}
        for style in (("file", "native") if native else ("file", *PROTOTYPES)):
            actual = migrate(files, keys, style)
            tally = cost(files, actual, keys if style != "file" else {})
            if style != "file":
                renamed = {"other." + k.split(".")[-1]: v for k, v in keys.items()}
                tally["key_rename"] = cost(actual, migrate(files, renamed, style), {})["touched"]
            metrics[style] = tally
            folder = base / style
            binary = native if style == "native" else old
            cmd, ready = install(folder, entry, actual, keys, style, binary)
            if style != "native":
                require(ready == files, f"{style}/{top}: did not restore old files")
            record = observe(folder, cmd, ready, case, vectors)
            if style == "file":
                if top != AUDIO:
                    archive = ARCHIVE["projects"][top]
                    expected = {key: archive["hardware"][key]["sha256"] for key in TARGETS}
                    require(record["hardware"] == expected and record["pins"] == archive["pins"],
                            f"{top}: old outputs differ from stage 19")
                reference = result["expected"] = record
            else:
                require(record == reference, f"{top}/{style}: {record} differs from {reference}")
                folder2 = base / "renamed" / style
                cmd2, ready2 = install(folder2, entry, migrate(files, renamed, style),
                                       renamed, style, binary)
                require(observe(folder2, cmd2, ready2, case, vectors) == reference,
                        f"{top}/{style}: key rename changed hardware")
            if native and style == "native" and top != AUDIO:
                from .native import check
                result.update(check(folder, cmd, top, case, full))
            if top == AUDIO:
                tally.update(exercise(base, binary, style, entry, files, keys,
                                      case, vectors, reference))
        print(top, len(vectors.vectors), "samples,", ", ".join(metrics), flush=True)
        return result


def run(old, native=None, full=False):
    require(sha256(old.read_bytes()).hexdigest() == ARCHIVE["compiler"], "wrong stage 19 binary")
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = {t: pool.submit(compare, t, old, native, full) for t in [*reversed(SAMPLES), AUDIO]}
        results = {top: task.result() for top, task in tasks.items()}
    return dict(compiler=sha256((native or old).read_bytes()).hexdigest(), projects=results)
