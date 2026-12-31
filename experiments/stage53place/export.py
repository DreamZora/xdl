"""Reproduce one archived 50 MHz soft Product layout, retaining the routed files."""
import argparse
import json
from pathlib import Path

from . import MODES, SEEDS
from .build import environment, route, synth
from .check import load
from .replay import packed
from ..rtl_map.audit import require


def export(root, exe, op, seed):
    data, reports = load()
    share, model, tools = environment(exe)
    key = f"{op}/fixed/{seed}"
    root.mkdir(parents=True)
    mapped = synth(root/f"{op}-mapped", op, "mapped", exe, model)
    require(mapped == data["mappings"][op+"/mapped"], "different Product mapping")
    source = root/f"{op}-free-41"
    source.mkdir()
    sites = reports[op+"/free/41"]["logic_sites"]
    (source/"sites.json").write_text(json.dumps(sites, sort_keys=True))
    row, report = route(root, share, (op, "fixed", seed))
    require(row == data["routes"][key] and report == reports[key], "different physical implementation")
    work = root/key.replace("/", "-")
    replay = packed(work, model, op)
    require(replay == data["packed"][row["packed_v"]], "different packed replay")
    result = dict(case=key, tools=tools, route=row, replay=replay)
    (root/"verified.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    print(work, row["timing"]["slack_ps"], "ps internal setup slack, automatic pins")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--op", choices=MODES, required=True)
    cli.add_argument("--seed", type=int, choices=SEEDS, default=71)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--out", type=Path, required=True, help="new directory")
    args = cli.parse_args()
    export(args.out.resolve(), args.compiler.resolve(strict=True), args.op, args.seed)


if __name__ == "__main__":
    main()
