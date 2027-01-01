"""Produce one fresh hardware image, with no host toolchain reachable from Xumi."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage133bind.sandbox import libs
from .verify import require


def implement(xumi: Path, data: Path, inputs: Path, top: str, out: Path, seed: int,
              *args: str, reject=False):
    """Mount only the explicit inputs, not the checkout or other deliveries."""
    xumi = xumi.resolve(strict=True)
    require(not out.exists() and not out.is_symlink(), f"output exists: {out}")
    require(not any(p.is_symlink() for p in inputs.rglob("*")), "input symlink")
    require({p.name for p in data.iterdir()} == {"device.json", "switches.bin"}, data)
    # Xumi creates and publishes a fresh directory inside an empty bind
    # mount. The parent may have old images; none is visible to production.
    with TemporaryDirectory(dir=out.parent) as tmp:
        args = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--tmpfs", "/tmp",
                "--ro-bind", xumi, "/xumi", *libs([xumi]),
                "--ro-bind", inputs.resolve(), "/input", "--chdir", "/input",
                "--ro-bind", (data / "device.json").resolve(), "/data/device.json",
                "--ro-bind", (data / "switches.bin").resolve(), "/data/switches.bin",
                "--bind", Path(tmp).resolve(), "/out",
                "/xumi", "implement", top, *args, "--device-data", "/data", "--pins", "pins.json",
                "--seed", str(seed), "--out", "/out/design"]
        result = subprocess.run(args, capture_output=True, text=True, timeout=240)
        produced = Path(tmp) / "design"
        if reject:
            require(result.returncode == 1 and not result.stdout and result.stderr.strip()
                    and not any(Path(tmp).iterdir()), (args, result.returncode, result.stderr[-1000:]))
            return result.stderr.strip()
        require(result.returncode == 0, (top, seed, result.returncode, result.stderr[-2048:]))
        for name in ("circuit.json", "image.bit", "layout.json", "report.json"):
            path = produced / name
            require(path.is_file() and path.stat().st_size and not path.is_symlink(), path)
        require(not produced.is_symlink() and not out.exists(), "invalid output")
        produced.rename(out)
