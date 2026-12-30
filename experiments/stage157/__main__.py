"""Verify the built-in examples and recover from three authoring mistakes in isolation."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage72 import require

HERE = Path(__file__).resolve().parent


def check(exe, static, minimal):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        run = isolated_run(work, exe, runtime=() if static else RUNTIME)
        topics = {"syntax", "parameters", "sync", "E_SYNTAX", "E_TYPE", "E_DIV"}
        optional = {"array_collect", "if"}
        if minimal:
            for name in optional:
                run("explain", name, error="E_REQUEST")
        else:
            topics.update(optional)
        index = run("explain").decode().splitlines()
        require({line.split()[0] for line in index if line.startswith("  ")} == topics, index)
        run("explain", "not_a_topic", error="E_REQUEST")

        def replay(file, data, *args):
            trace = run(file, *args, "--sim", "-", data=data).splitlines()
            summary = json.loads(trace[-1])
            require(summary["checked"] == len(data.splitlines()) == len(trace)-1, summary)
            return summary["checked"]

        def cases(name, rows, *args):
            data = "".join(json.dumps(dict(inputs=x, expect=y)) + "\n" for x, y in rows)
            return replay(name + ".xdl", data.encode(), *args)

        # Feed the published examples back unchanged, including all their comments.
        published = 0
        for name in sorted(topics):
            file = name + ".xdl"
            source = run("explain", name)
            (work/file).write_bytes(source)
            samples = b"".join(line[3:] for line in source.splitlines(keepends=True)
                               if line.startswith(b"// {"))
            require(samples, name)
            published += replay(file, samples)
        independent = cases("parameters", [({"d": 1}, {"q": 1})], "-P", "W=1")
        independent += cases("syntax", [({"a": 31, "b": 31}, {"sum": 62})], "-P", "W=5")
        independent += cases("E_DIV", [({}, {"bytes": 1})], "-P", "BITS=8")
        if not minimal:
            independent += cases("if", [({"d": 1}, {"q": 0})], "-P", "MODE=2")
            independent += cases("array_collect", [
                ({"d": n}, {"q": (n % 4) * 4 + n // 4}) for n in range(16)
            ])
        independent += cases("E_TYPE", [
            ({"a": a % 16, "b": b % 16}, {"lt": int(a < b)})
            for a in range(-8, 8) for b in range(-8, 8)
        ])

        # Integer 0 is not a boolean, even on a build without static if.
        run("parameters.xdl", "-P", "HIGH=0", error="5:44: E_PARAM")
        run("parameters.xdl", "-P", "INDEX=false", error="E_PARAM")
        run("parameters.xdl", "-P", "W=0", error="E_PARAM")
        require(run("explain", "parameters") == (work/"parameters.xdl").read_bytes(), "parameters")
        independent += cases("parameters", [({"d": 4}, {"q": 1}), ({"d": 8}, {"q": 0})],
                             "-P", "HIGH=false", "-P", "INDEX=2")

        # A let after next is now legal. A late register still fails.
        order = (HERE/"order.xdl").read_text()
        late = order.replace("reg saved: bit = 0\n        next saved = d",
                             "next saved = d\n        reg saved: bit = 0")
        (work/"order.xdl").write_text(late)
        run("order.xdl", error="order.xdl:4:9: E_SYNTAX")
        require(run("explain", "E_SYNTAX") == (work/"E_SYNTAX.xdl").read_bytes(), "E_SYNTAX")
        (work/"order.xdl").write_text(order)
        independent += replay("order.xdl", (HERE/"order.jsonl").read_bytes())

        # The nat parameter now works without changing the source.
        if not minimal:
            (work/"flag.xdl").write_bytes((HERE/"flag.xdl").read_bytes())
            independent += replay("flag.xdl", (HERE/"flag.jsonl").read_bytes())
            independent += cases("flag", [({"d": 1}, {"q": 0})], "-P", "FLAG=1")

        sign = (HERE/"sign.xdl").read_text()
        (work/"sign.xdl").write_text(sign)
        run("sign.xdl", error="sign.xdl:2:18: E_TYPE")
        require(run("explain", "E_TYPE") == (work/"E_TYPE.xdl").read_bytes(), "E_TYPE")
        (work/"sign.xdl").write_text(sign.replace("a < b", "a < as_sint(b)"))
        independent += replay("sign.xdl", (HERE/"sign.jsonl").read_bytes())
        print(json.dumps(dict(topics=len(topics), published=published, independent=independent,
                              corrections=3)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    parser.add_argument("--minimal", action="store_true")
    args = parser.parse_args()
    check(args.compiler.resolve(strict=True), args.static_orc, args.minimal)
