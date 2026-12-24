"""Expand 6a cycles into explicit events and check holds as well as active edges."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage6a.oracle import _check, load_cases
from .runner import invoke


def trajectory(case, edge):
    clk = int(edge == "falling")
    for i, (inputs, after, *before) in enumerate(case.vectors):
        if edge:
            if i and edge != "both":
                # Return the clock without changing the data or the result.
                clk ^= 1
                previous, held, *_ = case.vectors[i-1]
                yield dict(previous, clk=clk), held
            # Setup inputs separately. A ready/valid output may change here.
            expected = (before[0] if before else case.vectors[i-1][1]) if i else None
            yield dict(inputs, clk=clk), expected
            clk ^= 1
            inputs = dict(inputs, clk=clk)
        yield inputs, after


def replay(binary, case, edge):
    source = case.source.read_text()
    if edge:
        source = edit(source, "rising(clk)", f"{edge}(clk)")
    args = ["--events", "-"]
    for name, value in case.params.items():
        args.extend(["-P", f"{name}={value}"])
    events = list(trajectory(case, edge))
    data = "".join(json.dumps(dict(inputs=inputs)) + "\n" for inputs, _ in events)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "input.xdl").write_text(source)
        result = invoke(work, binary, args, data)
    lines = result.stdout.splitlines()
    if result.returncode or result.stderr or len(lines) != len(events) + 1:
        raise ValueError(f"{case.top} {case.params} {edge}: {result.returncode} "
                         f"{len(lines)} lines, {result.stderr}")
    _check(lines.pop(), dict(engine="interpreter", status="ok", events=len(events),
                             checked=0), "completion")
    checked = 0
    for i, ((inputs, after), line) in enumerate(zip(events, lines, strict=True), 1):
        label = f"{case.top} {case.params} {edge} event {i} inputs={inputs}"
        if after is None:  # 6a has no oracle for the first setup before reset.
            observed = json.loads(line)["after"]
            if not isinstance(observed, dict) or observed.keys() != case.vectors[0][1].keys():
                raise ValueError(f"{label}: missing initial observations")
            _check(line, dict(event=i, after=observed), label)
        else:
            _check(line, dict(event=i, after=after), label)
            checked += 1
    return len(events), checked


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    binary = cli.parse_args().compiler.resolve(strict=True)
    digest = sha256(binary.read_bytes()).hexdigest()
    jobs = total = checked = 0
    for case in load_cases():
        edges = ("rising", "falling", "both") if "rst" in case.vectors[0][0] else (None,)
        for edge in edges:
            n, count = replay(binary, case, edge)
            jobs += 1
            total += n
            checked += count
    if (jobs, total, checked) != (89, 26718, 26640) or sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("event coverage or binary changed")
    print(f"{jobs} cases, {total} events, {checked} independently checked, compiler sha256 {digest}")


if __name__ == "__main__":
    main()
