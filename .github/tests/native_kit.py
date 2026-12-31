"""Package a target build and test its extracted bytes outside the checkout."""
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

target, platform = sys.argv[1:]
binary = "xumi.exe" if platform.startswith("windows-") else "xumi"
program = Path("target", target, "release", binary)
runner = ["qemu-arm", "-L", "/usr/arm-linux-gnueabihf"] if platform == "linux-armv7" else []
version = subprocess.check_output([*runner, str(program), "--version"], text=True).split()[1]
revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
archive = Path("dist", f"xumi-{version.replace('-alpha.', 'a').replace('-beta.', 'b')}-{platform}.tar.gz")
archive.parent.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    (root / "START.md").write_text(
        f"# Xumi {version} · {target}\n\nSource: https://github.com/DreamZora/xumi/tree/{revision}\n\n"
        f"```\n./{binary} examples/blink/Blink.xum --emit sv\n"
        f"./{binary} examples/blink/Blink.xum -P CLK_HZ=12 --sim examples/blink/short.jsonl\n```\n",
        encoding="utf-8")
    with tarfile.open(archive, "x:gz") as out:
        out.add(program, binary)
        out.add(root / "START.md", "START.md")
        for name in ("LICENSE", "LICENSE.zh-CN.md", "RIGHTS.md", "stdlib", "examples/blink/short.jsonl"):
            out.add(name)
        out.add("examples/blink/compare/Blink.xum", "examples/blink/Blink.xum")
    kit = root / "kit"
    with tarfile.open(archive) as packed:
        packed.extractall(kit, filter="data")

    def run(*args):
        return subprocess.check_output([*runner, str(kit / binary), *args], cwd=kit, text=True)

    run("catalog", "check", "--std", "--library-root", "stdlib")
    blink = "examples/blink/Blink.xum"
    if "module Blink" not in run(blink, "--emit", "sv"):
        raise SystemExit("missing Blink RTL")
    result = json.loads(run(blink, "-P", "CLK_HZ=12", "--sim", "examples/blink/short.jsonl").splitlines()[-1])
    if result["checked"] != 5 or result["status"] != "ok":
        raise SystemExit(result)
    print(archive, result)
