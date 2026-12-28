"""Temporary, single-threaded instrumentation for the stage 74 diagnostic probe."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
GUARDS = """
thread_local! {
    static PHASES74: std::cell::Cell<[u128; 3]> = const { std::cell::Cell::new([0; 3]) };
}

pub fn phases74() -> [u128; 3] {
    PHASES74.get()
}

struct Scope74(usize, u128, Instant);
impl Scope74 {
    fn start(index: usize) -> Self {
        Self(index, phases74()[0], Instant::now())
    }
}

impl Drop for Scope74 {
    fn drop(&mut self) {
        let elapsed = self.2.elapsed().as_nanos();
        let mut totals = phases74();
        let nested_parse = totals[0] - self.1;
        totals[self.0] += elapsed.checked_sub(nested_parse).expect("nested parser interval");
        PHASES74.set(totals);
    }
}
"""
ANCHORS = (
    "                let mut module = syntax::parse(&self.text)?;",
    "        let m = source.parse()?;",
    "        let m = frame.source.parse()?;",
)
MISSING = 'Err("build with python3 -m experiments.stage74probe".into())'


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"expected a unique probe location: {old}")
    return text.replace(old, new)


def instrument(text):
    for i, anchor in enumerate(ANCHORS):
        indent = anchor[:len(anchor)-len(anchor.lstrip())]
        text = replace_once(text, anchor, f"{indent}let _phase = Scope74::start({i});\n{anchor}")
    return text + GUARDS


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def build(srcdir: Path, out: Path):
    srcdir = srcdir.resolve(strict=True)
    out = out.resolve()
    if out.is_relative_to(srcdir / "src") or out.is_relative_to(srcdir / "examples"):
        raise ValueError("choose an output outside the copied source trees")
    out.mkdir(parents=True)
    work = out / "snapshot"
    work.mkdir()
    for name in ("build.rs", "Cargo.toml", "Cargo.lock"):
        shutil.copyfile(srcdir / name, work / name)
    shutil.copytree(srcdir / "src", work / "src")
    # Cargo checks explicit example manifests during discovery. A source kit
    # can omit examples, so supply the host's diagnostic harness separately.
    shutil.copytree(ROOT / "examples", work / "examples")
    project = work / "src/project.rs"
    probe = work / "examples/stage74.rs"
    records = {str(p.relative_to(work)): digest(p) for p in work.rglob("*") if p.is_file()
               and (p.suffix == ".rs" or p.name in ("Cargo.lock", "Cargo.toml"))}
    project.write_text(instrument(project.read_text()))
    probe.write_text(replace_once(probe.read_text(), MISSING, "Ok(xdl::project::phases74())"))
    subprocess.run(["cargo", "build", "--release", "--locked", "--example", "stage74",
                    "--target-dir", out], cwd=work, check=True)
    binary = out / "release/examples/stage74"
    record = dict(original=records, project=digest(project), probe=digest(probe), binary=digest(binary))
    (out / "probe.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return binary
