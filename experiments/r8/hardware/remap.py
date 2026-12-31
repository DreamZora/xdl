"""Check the final reset pins and re-export the exact four hardware inputs."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .runner import CLOCKS, FILES, TOP, digest, project

HERE = Path(__file__).resolve().parent


def controls(definitions):
    assertion = dict(signal="rst_n", active_high=False)
    domains, links, writes = {}, {}, {}
    for name, module in definitions.items():
        for domain, record in module.get("domains", {}).items():
            if name == TOP:
                expected = dict(**assertion, mode="async_sync", release_stages=2)
            else:
                expected = dict(signal=f"xumi${domain}$reset", active_high=True,
                                mode="async", release_stages=0)
            expected["priority"] = "before_update"
            if record["reset"] != expected:
                raise ValueError(f"{name}.{domain}: expected physical reset {expected}")
            domains[f"{name}.{domain}"] = expected["signal"]
        for site, entry in module["instances"].items():
            child = definitions[entry["definition"]]
            for domain in child.get("domains", {}):
                local = f"xumi${domain}$reset"
                parent = "serial" if site == "transmitter" else "sys" if name == TOP else "core"
                actual = f"xumi${parent}$reset"
                pin = entry["pins"][local]
                if (pin["references"] != [actual] or pin.get("generated") != "synchronized_reset"
                        or any(pin[fmt]["name"] != local for fmt in FILES)):
                    raise ValueError(f"{name}.{site}.{local}: wrong reset from {actual}")
                links[f"{name}.{site}.{local}"] = actual
        for bank, info in module.get("memories", {}).items():
            if info["write"] is not None:
                writes[f"{name}.{bank}"] = info["write"].get("async_assertion")
    if (len(links) != 17 or any(domains[f"{TOP}.{d}"] != "rst_n" for d in CLOCKS)
            or writes != {"R8Top.bytes$slots": assertion, "SharedRam.cells": assertion}):
        raise ValueError("missing release connections or wrong direct assertion on RAM writes")
    return dict(domains=domains, pins=links, writes=writes)


def verify(compiler, previous=None):
    with TemporaryDirectory(prefix="r8-final-map-") as tmp:
        path = Path(tmp)
        after = path/"after"
        info = project(after, compiler)
        reset = controls(json.loads((after/"map.json").read_bytes())["definitions"])
        if previous:
            before = path/"before"
            old = project(before, previous)
            prior_binary = digest(previous)
            for file in FILES.values():
                if (after/file).read_bytes() != (before/file).read_bytes():
                    raise ValueError(f"{file}: byte difference between compiler revisions")
        else:
            record = json.loads((HERE/"results.json").read_bytes())
            old = record["project"]
            prior_binary = record["tools"]["compiler_sha256"]
        for key in ("sources", "images", "graph", "instances"):
            if old[key] != info[key]:
                raise ValueError(f"changed R8 project {key}")
        exports = {}
        for target in FILES:
            stats = info["exports"][target]
            exports[target] = {k: stats[k] for k in ("sha256", "bytes")}
            if not exports[target].items() <= old["exports"][target].items():
                raise ValueError(f"{target}: different hardware input")
        return dict(compiler=digest(compiler), replay_compiler=prior_binary,
                    compared_bytes=bool(previous), netmap=info["netmap"],
                    replay_netmap=old["netmap"], exports=exports, resets=reset)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--previous", type=Path, help="also recompile the previous version and compare bytes")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    previous = args.previous.resolve(strict=True) if args.previous else None
    if args.json and args.json.resolve() in (compiler, previous):
        cli.error("choose a separate report file")
    report = verify(compiler, previous)
    print("verified 4 outputs, 17 release bindings, 2 asynchronous RAM guards", report["netmap"])
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
