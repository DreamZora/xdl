"""Explain possible Xumi dependencies from a signal or --sim mismatch."""
import argparse
import json
from pathlib import Path

from . import Graph, mismatch


def value(text):
    if text.startswith("0b"):
        return text
    if text.startswith("{"):
        return json.loads(text)
    return int(text, 0)


def location(span):
    return f"{span['file']}:{span['line']}:{span['column']}"


def show(result):
    q = result["query"]
    print("query", json.dumps(q, ensure_ascii=False))
    print(result["direction"], "static candidates only (not proven causes), masks in hex")
    for row in result["rows"]:
        via = f"#{row['parent']} {row['via']}" if row["parent"] is not None else "start"
        if "driver" in row:
            driver = row["driver"]
            detail = f"{driver['kind']} {driver.get('op', '')} {location(driver)}"
        elif "boundary" in row:
            mem = row["boundary"]
            detail = f"{mem['mode']} {mem['memory']} {location(mem['read'])}"
        else:
            detail = f"{row.get('state', row['role'])} {location(row['declaration'])}"
        print(f"#{row['id']} ({via}) {row['sample']} {row['phase']} "
              f"{row['path']} {row['bits']}  {detail}")
    if result["stopped"]:
        print("stopped at", ", ".join(result["stopped"]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("ir", type=Path, help="Xumi --emit ir JSON")
    cli.add_argument("--netmap", type=Path, help="cross-check --emit netmap and attach gate names")
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--path", help="top signal or fully qualified Top.instance.signal")
    source.add_argument("--mismatch", type=Path, help="file containing --sim E_MISMATCH")
    cli.add_argument("--sample", type=int, help="1-based sample for --path")
    cli.add_argument("--phase", choices=("before", "after"))
    cli.add_argument("--edge", choices=("rising", "falling"), help="require this IR clock edge")
    cli.add_argument("--expected", type=value, help="integer, full 0b01xx word or {value,known} JSON")
    cli.add_argument("--actual", type=value)
    cli.add_argument("--bit", type=int, help="restrict to this bit, LSB is 0")
    cli.add_argument("--direction", default="upstream", choices=("upstream", "downstream"))
    cli.add_argument("--history", default=1, type=int, help="adjacent samples to include (0..32)")
    cli.add_argument("--limit", default=48, type=int, help="max rows (1..4096)")
    cli.add_argument("--json", action="store_true", help="include spans and reference sites")
    args = cli.parse_args()
    try:
        if args.mismatch:
            if any(x is not None for x in (args.sample, args.phase, args.expected, args.actual)):
                cli.error("--mismatch already supplies sample, phase, expected and actual")
            query = mismatch(args.mismatch.read_text())
        else:
            if args.sample is None:
                cli.error("--path requires --sample")
            query = dict(path=args.path, sample=args.sample, phase=args.phase or "after",
                         expected=args.expected, actual=args.actual)
        graph = Graph(json.loads(args.ir.read_bytes()),
                      json.loads(args.netmap.read_bytes()) if args.netmap else None)
        result = graph.trace(**query, history=args.history, limit=args.limit,
                             direction=args.direction, bit=args.bit, edge=args.edge)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as error:
        cli.error(str(error))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        show(result)


if __name__ == "__main__":
    main()
