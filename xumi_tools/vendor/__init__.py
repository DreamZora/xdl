"""Pin and materialize local Xumi library files independently of compilation."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory

from xumi_tools.project.manifest import ProjectError, encoded

from .git import acquire, object_directory
from .manifest import load, source_path


def digest(data):
    return sha256(data).hexdigest()


def read_file(path, code):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ProjectError(code, f"{path}: expected an ordinary, unlinked file")
        return path.read_bytes()
    except OSError as error:
        raise ProjectError(code, f"{path}: {error}") from error


def record_checksum(record):
    body = {k: v for k, v in record.items() if k != "record_sha256"}
    return digest(encoded(body))


def lock_data(path):
    raw = read_file(path, "E_VENDOR_LOCK")
    try:
        record = json.loads(raw)
        if (set(record) != {"format", "sources", "sha256", "record_sha256"}
                or record["record_sha256"] != record_checksum(record)
                or record["format"] != "xumi-vendor-v1" or encoded(record) != raw
                or not record["sha256"] or not isinstance(record["sha256"], dict)):
            raise ValueError("invalid lock encoding")
        for filename, checksum in record["sha256"].items():
            source_path(filename)
            if not re.fullmatch(r"[0-9a-f]{64}", checksum):
                raise ValueError(f"invalid digest at {filename}")
        return record
    except (TypeError, ValueError) as error:
        raise ProjectError("E_VENDOR_LOCK", f"{path}: {error}") from error


def inventory(directory):
    """Never remove a file or even an empty directory not accounted for by the old lock."""
    result = {}
    if directory.is_symlink() or not directory.is_dir():
        raise ProjectError("E_VENDOR_DIRTY", f"{directory}: expected a real directory")
    pending = [directory]
    while pending:
        parent = pending.pop()
        children = list(parent.iterdir())
        if not children:
            raise ProjectError("E_VENDOR_DIRTY", f"unmanaged empty directory: {parent}")
        for path in children:
            if path.is_symlink():
                raise ProjectError("E_VENDOR_DIRTY", f"symbolic link: {path}")
            if path.is_dir():
                pending.append(path)
            else:
                data = read_file(path, "E_VENDOR_DIRTY")
                result[path.relative_to(directory).as_posix()] = digest(data)
    return result


def blobs(cache, checksums, fetched):
    """Verify all entries before making any missing cache entries visible."""
    missing, contents = {}, {}
    for filename, checksum in checksums.items():
        path = cache / checksum
        if fetched is not None and not os.path.lexists(path):
            missing[path] = data = fetched[filename]
        else:
            data = read_file(path, "E_VENDOR_CACHE")
        if digest(data) != checksum:
            raise ProjectError("E_VENDOR_CACHE", f"{filename}: invalid cached content {checksum}")
        contents[filename] = data
    if missing:
        cache.mkdir(parents=True, exist_ok=True)
        for path, data in missing.items():
            with NamedTemporaryFile(dir=cache) as temp:
                temp.write(data)
                temp.flush()
                os.link(temp.name, path)
    return contents


def publish(directory, contents, lockfile, record, replace):
    """Stage complete files on the same filesystem. Restore the previous tree on errors."""
    with TemporaryDirectory(dir=directory.parent, prefix=".xumi-stage-") as tmp:
        stage = Path(tmp) / "new"
        previous = Path(tmp) / "previous"
        if replace:
            for filename, data in contents.items():
                path = stage / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        if record:
            lock = Path(tmp) / "lock"
            lock.write_bytes(encoded(record))
        if replace and directory.exists():
            directory.rename(previous)
        installed = False
        try:
            if replace:
                stage.rename(directory)
                installed = True
            if record:
                lock.replace(lockfile)
        except OSError:
            if installed:
                directory.rename(stage)
            if previous.exists():
                previous.rename(directory)
            raise


def vendor(manifest, cache, *, action="offline", ca_file=None):
    if action not in ("offline", "fetch", "write-lock"):
        raise ProjectError("E_VENDOR_SPEC", "unknown vendor action")
    manifest = Path(manifest).resolve(strict=True)
    root = manifest.parent
    directory, lockfile = root / "vendor", root / "vendor.lock"
    cache = Path(os.path.abspath(cache))
    if (cache.resolve() != cache or cache in (root, directory, lockfile)
            or directory in cache.parents or lockfile in cache.parents or ".git" in cache.parts):
        raise ProjectError("E_VENDOR_PATH", f"unsafe cache path: {cache}")
    sources, bindings = load(manifest)
    prior = lock_data(lockfile) if os.path.lexists(lockfile) else None
    names = {f"{n}/{p}" for n, spec in sources.items() for p in spec["files"]}
    if action != "write-lock":
        if not prior or prior["sources"] != sources or names != prior["sha256"].keys():
            raise ProjectError("E_VENDOR_LOCK", "missing or stale vendor.lock")
    existing = inventory(directory) if os.path.lexists(directory) else None
    if existing is not None and (not prior or existing != prior["sha256"]):
        raise ProjectError("E_VENDOR_DIRTY", "vendor/ contains local changes or unmanaged files")

    fetched = None
    record = prior
    if action != "offline":
        local = {}
        for source in sources.values():
            path = source["git"]
            if not path.startswith("https://"):
                objects = object_directory(root, path)
                if local.setdefault(objects, source["rev"]) != source["rev"]:
                    raise ProjectError("E_VENDOR_CONFLICT", f"conflicting Git revisions: {path}")
                origin = (root / path).resolve(strict=True)
                if cache == origin or origin in cache.parents or directory in origin.parents:
                    raise ProjectError("E_VENDOR_PATH", "keep the source separate from cache and vendor")
        fetched = {}
        for name, source in sources.items():
            files = acquire(root, name, source, ca_file)
            fetched.update({f"{name}/{p}": data for p, data in files.items()})
        record = dict(format="xumi-vendor-v1", sources=sources,
                      sha256={p: digest(data) for p, data in fetched.items()})
        record["record_sha256"] = record_checksum(record)
        if action == "fetch" and record != prior:
            raise ProjectError("E_VENDOR_LOCK", "Git contents differ from vendor.lock")
    contents = blobs(cache, record["sha256"], fetched)
    if action != "offline":
        # Network requests may outlive an editor save. Recheck before moving any project files.
        latest = lock_data(lockfile) if os.path.lexists(lockfile) else None
        current = inventory(directory) if os.path.lexists(directory) else None
        if latest != prior or current != existing or load(manifest) != (sources, bindings):
            raise ProjectError("E_VENDOR_CHANGED", "project or vendor/ changed during fetch")
    replace = existing != record["sha256"]
    if replace or record != prior:
        publish(directory, contents, lockfile, record if record != prior else None, replace)
    return dict(format="xumi-vendor-result-v1", action=action, installed=replace,
                libraries=bindings, files=len(contents), lock_sha256=digest(encoded(record)))
