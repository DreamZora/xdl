"""Read selected blobs without a checkout, filesystem filters or source Git configuration."""

from hashlib import new
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.project.manifest import ProjectError


def object_directory(root, path):
    repo = (root / path).resolve(strict=True)
    gitdir = repo / ".git" if (repo / ".git").is_dir() else repo
    objects = (gitdir / "objects").resolve()
    if not objects.is_dir() or os.pathsep in str(objects):
        raise ProjectError("E_VENDOR_GIT", f"{path}: unsupported local object directory")
    return objects


def acquire(root, name, spec, ca_file):
    git = shutil.which("git")
    if not git:
        raise ProjectError("E_VENDOR_GIT", "Git executable not found")
    remote, rev = spec["git"], spec["rev"]
    algorithm = "sha1" if len(rev) == 40 else "sha256"
    with TemporaryDirectory(prefix="xumi-git-") as work:
        env = dict(PATH=os.defpath, HOME=work, LC_ALL="C", XDG_CONFIG_HOME=work,
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_TERMINAL_PROMPT="0", GIT_PROTOCOL_FROM_USER="0",
                   GIT_ALLOW_PROTOCOL="https", GIT_LITERAL_PATHSPECS="1",
                   GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
        command = [str(Path(git).resolve()), "-c", f"core.hooksPath={os.devnull}",
                   "-c", "http.followRedirects=false", "-c", "http.sslVerify=true",
                   "-c", "credential.helper=", "-c", "fetch.fsckObjects=true"]

        def run(*args):
            result = subprocess.run([*command, *args], capture_output=True, cwd=work,
                                    env=env, timeout=90, stdin=subprocess.DEVNULL)
            if result.returncode:
                detail = result.stderr.decode(errors="replace").strip()[:500]
                raise ProjectError("E_VENDOR_GIT", f"{name}: git {args[0]} failed: {detail}")
            return result.stdout

        run("init", "--bare", "--quiet", "--template=", f"--object-format={algorithm}")
        if remote.startswith("https://"):
            if ca_file:
                env["GIT_SSL_CAINFO"] = str(ca_file.resolve(strict=True))
            run("fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--depth=1",
                "--no-auto-maintenance", "--no-write-fetch-head", "--", remote, rev)
        else:
            # Only read the object store. Never invoke upload-pack in the local source repo.
            env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(object_directory(root, remote))

        if run("cat-file", "-t", rev) != b"commit\n":
            raise ProjectError("E_VENDOR_REV", f"{name}: expected commit, got another object type")
        tree = run("ls-tree", "-rz", "--full-tree", rev, "--", *spec["files"])
        result = {}
        for line in tree.split(b"\0"):
            if not line:
                continue
            header, raw_path = line.split(b"\t", 1)
            mode, kind, oid = header.decode("ascii").split()
            path = raw_path.decode("utf-8")
            if mode != "100644" or kind != "blob" or path not in spec["files"] or path in result:
                raise ProjectError("E_VENDOR_PATH", f"{name}: expected a plain source file: {path!r}")
            data = run("cat-file", "blob", oid)
            if new(algorithm, f"blob {len(data)}\0".encode() + data).hexdigest() != oid:
                raise ProjectError("E_VENDOR_GIT", f"{name}: invalid Git blob at {path}")
            result[path] = data
        missing = set(spec["files"]) - result.keys()
        if missing:
            raise ProjectError("E_VENDOR_PATH", f"{name}: absent at {rev}: {sorted(missing)}")
        return result
