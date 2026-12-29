"""Sample the strict reader, input lifetime, reconstruction and comparison separately."""
import argparse
from pathlib import Path
import subprocess

from ..stage74 import digest
from ..stage74.report import require
from ..stage82delivery import read
from ..stage88generate.probe import insert, marker as snapshot
from ..stage88generate.review import validate
from ..stage88release import flags
from ..stage88release.prepare import confirm, save
from .build import binary, compile_tree, extract, source

MODES = ("verify", "reordered", "tables")


def marker(expr):
    return snapshot(expr).replace('eprintln!("{}', 'eprintln!("OBS {}')


def instrument(tree, role):
    path = tree / "src/main.rs"
    parse = "verify_map" if role == "A" else "SavedMap"
    end = f"let saved = {parse}::parse(&read_source(map)?)"
    insert(path, end, marker('"built"') + "let text = read_source(map)?;" +
           marker('"read"') + f"let saved = {parse}::parse(&text)")
    end = '.map_err(|e| format!("{map}: E_STALE_MAP: invalid JSON: {e}"))?;'
    insert(path, end, end + marker('"decoded"') + "drop(text);" + marker('"released"'))
    end = 'let mut verified = vec!["map"];'
    insert(path, end, marker('"accepted"') + end)
    end = "verified.push(target);"
    insert(path, end, end + marker('format!("file/{target}")'))
    path = tree / "src/verify_map.rs"
    end = "let raw: &RawValue = serde_json::from_str(text)?;"
    insert(path, end, end + marker('"syntax"'))
    path = tree / "src/rtl/mapping.rs"
    end = 'map["format"] = json!("xdl-netmap-v1");'
    insert(path, end, end + marker('"rtl-map"'))
    end = "lines += text.lines().count();"
    insert(path, end, end + marker('format!("render/{target}/{symbol}")') +
           "drop(text);" + marker('format!("release/{target}/{symbol}")'))
    end = "self.compare_map(&saved, current)"
    insert(path, end, marker('"compare"') + end)


def collect(root, reference):
    controls = read(reference / "controls.json.gz")
    validate(controls)
    scratch = root / "probes"
    scratch.mkdir()
    results = {}
    for role in "AB":
        tree = scratch / role
        extract(tree, role)
        instrument(tree, role)
        compile_tree(tree)
        exe = binary(scratch, role)
        cases = {}
        results[role] = dict(program=digest(exe), source=source(tree), cases=cases)
        for name, data in controls["systems"].items():
            folder = reference / "systems" / name
            confirm(folder, data)
            for mode in MODES:
                proc = subprocess.run([exe, *data["args"], *flags("netmap", mode)],
                                      cwd=folder, capture_output=True, timeout=60)
                samples, err = [], []
                for line in proc.stderr.decode().splitlines(keepends=True):
                    if line.startswith("OBS "):
                        _, event, rss, highest = line.split()
                        samples.append([event, int(rss), int(highest)])
                    else:
                        err.append(line)
                reply = [proc.returncode, proc.stdout.decode(), "".join(err)]
                require(reply == data["replies"]["netmap"][mode], "probe changed result")
                cases[f"{name}/{mode}"] = dict(reply=reply, samples=samples)
                print(role, name, mode, samples[3], flush=True)
    save(root / "probe.json.gz", results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("reference", type=Path, help="prepared 88d workspace, read-only")
    opts = cli.parse_args()
    collect(opts.root.resolve(), opts.reference.resolve())
