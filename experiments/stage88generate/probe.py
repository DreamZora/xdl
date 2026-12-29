"""Sample Linux RSS immediately around render and serialization in isolated static builds."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage74 import digest
from ..stage74.report import require
from ..stage82delivery import read
from ..stage88release.prepare import confirm, save, stamp
from .build import binary, compile_tree, extract, source


def marker(label):
    return """
    {
        let status = std::fs::read_to_string("/proc/self/status").unwrap();
        let read = |key:&str| status.lines().find(|s| s.starts_with(key))
            .unwrap().split_whitespace().nth(1).unwrap().parse::<usize>().unwrap();
        eprintln!("{} {} {}", LABEL, read("VmRSS:"), read("VmHWM:"));
    }
    """.replace("LABEL", label)


def insert(path, old, new):
    text = path.read_text()
    require(text.count(old) == 1, old)
    path.write_text(text.replace(old, new))


def instrument(tree, role):
    path = tree / "src/rtl/mapping.rs"
    end = 'map["format"] = json!("xdl-netmap-v1");'
    insert(path, end, end + marker('"rtl-map"'))
    end = 'lines += text.lines().count();'
    insert(path, end, end + marker('format!("render/{target}/{symbol}")') +
           'drop(text);' + marker('format!("release/{target}/{symbol}")'))
    if role == "A":
        path = tree / "src/main.rs"
        end = r"bytes.push(b'\n');"
    else:
        end = r"output.push('\n');"
    insert(path, end, end + marker('"serialized"'))


def collect(root):
    read(root / "controls.json.gz")
    scratch = root / "probes"
    scratch.mkdir()
    for role in "AB":
        tree = scratch / role
        extract(tree, role)
        instrument(tree, role)
        compile_tree(tree)
    sample(root)


def sample(root):
    results = {}
    scratch = root / "probes"
    systems = read(root / "controls.json.gz")["systems"]
    for role in "AB":
        exe = binary(scratch, role)
        rows = {}
        results[role] = dict(program=digest(exe), source=source(scratch / role), cases=rows)
        for name, data in systems.items():
            folder = root / "systems" / name
            confirm(folder, data)
            with TemporaryDirectory() as tmp:
                target = Path(tmp) / "netmap"
                proc = subprocess.run([exe, *data["args"], "--emit", "netmap", "-o", target],
                                      cwd=folder, check=True, capture_output=True, timeout=60)
                require(not proc.stdout and stamp(target) == data["files"]["netmap"], "changed output")
                sample = []
                for line in proc.stderr.decode().splitlines():
                    event, rss, highest = line.split()
                    sample.append([event, int(rss), int(highest)])
                rows[name] = dict(samples=sample, output=stamp(target))
                print(role, name, sample[-1], flush=True)
    save(root / "probe.json.gz", results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    collect(cli.parse_args().root.resolve())
