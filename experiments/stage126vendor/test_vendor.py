"""Exercise the existing Git contract with the native CLI in an empty namespace."""

import functools
import json
import os
from pathlib import Path
import shutil
import subprocess

from experiments.stage20e import test_git
from experiments.stage20e.fixture import repository, tls_origin
from experiments.stage20e.test_git import entry


XUMI = Path(os.environ.get("XUMI_COMPILER", "target/release/xumi")).resolve()
GIT = Path(shutil.which("git"))
HTTPS = Path(subprocess.check_output([GIT, "--exec-path"], text=True).strip()) / "git-remote-https"


@functools.cache
def tools(*programs):
    files = set()
    for program in programs:
        result = subprocess.run(["ldd", program], text=True, capture_output=True)
        if result.returncode and "not a dynamic executable" not in result.stderr + result.stdout:
            raise RuntimeError(result)
        files.update(Path(word) for word in result.stdout.split() if word.startswith("/"))
    mounts = []
    for path in sorted(files.union(programs)):
        mounts.extend(("--ro-bind", path.resolve(strict=True), "/xumi" if path == XUMI else path))
    return mounts


class Vendor(test_git.GitTest):
    """Use the same fixtures and assertions as 20e; replace its Python CLI and mocked failures."""

    def isolated(self, *args, git=False, https=False, env=None, readonly_lock=False, data=b""):
        command = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv", "--tmpfs", "/tmp"]
        programs = [XUMI]
        if git:
            programs.append(GIT)
            command += ["--bind", self.root, self.root, "--dev", "/dev", "--proc", "/proc",
                        "--setenv", "PATH", str(GIT.parent)]
            if https:
                programs.append(HTTPS)
                command += ["--share-net"]  # The test server listens only on 127.0.0.1.
        else:
            command += ["--bind", self.app, self.app]
            if self.cache.exists():
                command += ["--bind", self.cache, self.cache]
        for key, value in (env or {}).items():
            command += ["--setenv", key, value]
        if readonly_lock:
            command += ["--ro-bind", self.lock, self.lock]
        command += [*tools(*programs), "--chdir", self.app, "/xumi", *args]
        return subprocess.run(command, capture_output=True, input=data, timeout=30)

    def cli(self, *args, error=None, readonly_lock=False, **env):
        fetch = "--fetch" in args or "--write-lock" in args
        result = self.isolated("vendor", self.spec, "--cache", self.cache, *args,
                               git=fetch, https="https://127.0.0.1:" in self.spec.read_text(),
                               env=env, readonly_lock=readonly_lock)
        if error:
            self.assertEqual(result.returncode, 1, result)
            self.assertFalse(result.stdout)
            failure = json.loads(result.stderr)
            self.assertEqual(failure["status"], "failed")
            self.assertEqual(failure["code"], error, failure)
            return failure
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def test_rollback_if_lock_cannot_be_published(self):
        first, second = repository(self.repo, "sha1")
        self.specify(entry(first))
        self.cli("--write-lock")
        old = self.lock.read_bytes(), self.op.read_bytes()
        self.specify(entry(second))
        self.cli("--write-lock", readonly_lock=True, error="E_VENDOR")
        self.assertEqual(old, (self.lock.read_bytes(), self.op.read_bytes()))
        self.assertFalse(list(self.app.glob(".xum-stage-*")))
        self.assertTrue(self.cli("--write-lock")["installed"])

    def test_edit_during_fetch_is_preserved(self):
        first, second = repository(self.repo, "sha1")
        self.specify(entry(first))
        self.cli("--write-lock")
        lock = self.lock.read_bytes()

        def edit():
            self.op.write_text("saved while fetching")

        with tls_origin(self.root, self.repo, on_request=edit) as (url, ca, _):
            self.specify(entry(second, remote=url))
            self.cli("--write-lock", "--ca-file", ca, error="E_VENDOR_CHANGED")
        self.assertEqual(self.op.read_text(), "saved while fetching")
        self.assertEqual(self.lock.read_bytes(), lock)

    def test_v1_lock_compatibility(self):
        # Exercise both directions across the original, byte-canonical v1 format.
        first, _ = repository(self.repo, "sha256")
        origin = self.root / "组件 𠀀"
        self.repo.rename(origin)
        self.specify(entry(first).replace("../repo", "../" + origin.name))
        self.cli("--write-lock")
        lock = self.lock.read_bytes()
        self.tree.rename(self.root / "native")
        expected = super().cli("--offline", PATH="")
        self.assertTrue(expected["installed"])
        self.tree.rename(self.root / "legacy")
        self.lock.unlink()
        super().cli("--write-lock")
        self.assertEqual(self.lock.read_bytes(), lock)
        self.tree.rename(self.root / "old-install")
        self.assertEqual(self.cli("--offline"), expected)

    def test_reject_unrecognized_fields_before_fetch(self):
        first, _ = repository(self.repo, "sha1")
        self.specify(entry(first) + 'extra = "ignored?"\n')
        self.cli("--write-lock", PATH="", error="E_VENDOR_SPEC")
        self.assertFalse(self.tree.exists() or self.lock.exists() or self.cache.exists())

    def test_source_name_prefixes_do_not_change_file_order(self):
        first, _ = repository(self.repo, "sha1")
        (self.app / "xumi.toml").write_text(test_git.PROJECT + '"other.math" = "vendor/math-b/math.xum"\n')
        self.specify(entry(first), entry(first, name="math-b", key="other.math"))
        self.cli("--write-lock")
        self.tree.rename(self.root / "last")
        self.assertTrue(self.cli()["installed"])
        self.assertFalse(self.op.samefile(self.tree / "math-b/impl/Op.xum"))

    def test_application(self):
        first, second = repository(self.repo, "sha256")
        args = ("Top.xum", "--library", "common.math=vendor/math/math.xum")

        def emit(fmt):
            result = self.isolated(*args, "--emit", fmt)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        def check(invert):
            rows = [dict(inputs=dict(x=i), expect=dict(q=i ^ invert)) for i in (0, 1)]
            data = "".join(json.dumps(row) + "\n" for row in rows).encode()
            result = self.isolated(*args, "--sim", "-", data=data)
            self.assertEqual(result.returncode, 0, result.stderr)
            a, b, end = map(json.loads, result.stdout.splitlines())
            self.assertEqual([a["after"], b["after"]], [r["expect"] for r in rows])
            self.assertEqual(end["checked"], 2)
            inventory = json.loads(emit("sources"))
            hashes = {r["path"]: r["sha256"] for r in inventory["files"] if r.get("key") == "common.math"}
            self.assertEqual(hashes, {"vendor/" + k: h for k, h in json.loads(self.lock.read_bytes())["sha256"].items()})
            return [emit(fmt) for fmt in ("sv", "v", "rtlil", "gates")]

        self.specify(entry(first))
        self.cli("--write-lock", error="E_VENDOR_GIT", PATH="")
        self.cli("--write-lock")
        base = check(1)
        self.specify(entry(second))
        self.cli("--write-lock")
        self.assertTrue(all(a and b and a != b for a, b in zip(base, check(0))))
        self.specify(entry(first))
        self.cli("--write-lock")
        self.assertEqual(check(1), base)
        self.tree.rename(self.root / "previous")
        self.assertEqual(self.isolated(*args, "--emit", "sv").returncode, 1)
        self.assertFalse(self.tree.exists())
        self.assertTrue(self.cli()["installed"])
        self.assertEqual(check(1), base)
