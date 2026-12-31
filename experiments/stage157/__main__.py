"""Replay built-in circuits and recover from authoring mistakes in isolation."""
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
        topics = {"syntax", "parameters", "sync", "cat", "bit_at", "ram",
                  "E_SYNTAX", "E_TYPE", "E_NAME", "E_DIV"}
        optional = {"array_collect", "if", "unpack", "sar"}
        if minimal:
            for name in optional:
                run("explain", name, error="E_REQUEST")
        else:
            topics.update(optional)
        index = run("explain").decode().splitlines()
        require({line.split()[0] for line in index if line.startswith("  ")} == topics, index)
        run("explain", "not_a_topic", error="Use cat(upper, lower), not concat")

        def replay(file, data, *args):
            trace = run(file, *args, "--sim", "-", data=data).splitlines()
            summary = json.loads(trace[-1])
            require(summary["checked"] == len(data.splitlines()) == len(trace)-1, summary)
            return summary["checked"]

        def cases(name, rows, *args):
            data = "".join(json.dumps(dict(inputs=x, expect=y)) + "\n" for x, y in rows)
            return replay(name + ".xum", data.encode(), *args)

        # Feed the published examples back unchanged, including all their comments.
        published = 0
        for name in sorted(topics):
            file = name + ".xum"
            source = run("explain", name)
            (work/file).write_bytes(source)
            samples = b"".join(line[3:] for line in source.splitlines(keepends=True)
                               if line.startswith(b"// {"))
            require(samples, name)
            published += replay(file, samples)
        # A query is not a language alias. The original sources must still fail.
        for name, code in [("concat", "E_CALL"), ("mode", "E_TYPE"),
                           ("bit", "E_SYNTAX" if minimal else "E_NAME")]:
            (work/"bad.xum").write_bytes((HERE/"missed"/(name + ".xum")).read_bytes())
            run("bad.xum", error=code)
        searches = {
            "cat": ["concat"], "bit_at": ["bit", "bits", "slice"],
            "parameters": ["where"], "syntax": ["arithmetic", "+&"], "E_TYPE": ["signed", "sint"],
            "E_NAME": ["reserved", "keyword", "keywords", "low", "high"],
            "ram": ["storage", "read_old", "memory"], "array_collect": ["array", "arrays"],
            "if": ["generate"], "unpack": ["pack", "struct"], "sar": ["invert", "repeat"],
            "sync": ["mux"],
        }
        for name, terms in searches.items():
            for term in terms:
                if name in topics:
                    require(run("explain", term) == (work/(name+".xum")).read_bytes(), term)
                else:
                    run("explain", term, error="E_REQUEST")
        independent = cases("cat", [
            ({"upper": h, "lower": l}, {"q": h*4+l})
            for h in range(8) for l in range(4)
        ])
        independent += cases("bit_at", [
            ({"word": n}, {"valid": n//8 % 2, "part": n//8 % 8}) for n in range(256)
        ])
        independent += cases("ram", [
            (dict(rst=rst, addr=addr, re=re, we=we, d=d), {"q": q})
            for rst, addr, re, we, d, q in [
                (1, 0, 0, 0, 0, 0), (0, 1, 0, 1, 42, 0), (0, 3, 0, 1, 7, 0),
                (0, 1, 1, 1, 13, 42), (0, 3, 0, 0, 0, 42), (0, 3, 1, 0, 0, 7),
                (1, 1, 1, 1, 255, 0), (0, 1, 1, 0, 0, 13),
            ]
        ])
        independent += cases("parameters", [({"d": 1}, {"q": 1})], "-P", "W=1")
        independent += cases("syntax", [({"a": 31, "b": 31}, {"sum": 62})], "-P", "W=5")
        independent += cases("E_DIV", [({}, {"bytes": 1})], "-P", "BITS=8")
        flip = "module flip(in d:uint[4], out q:uint[4]) { drive q = d ^ 15 }"
        for op in ("~d", "!d"):
            (work/"flip.xum").write_text(flip.replace("d ^ 15", op))
            run("flip.xum", error="word ^ mask")
        (work/"flip.xum").write_text(flip)
        independent += cases("flip", [({"d": n}, {"q": 15 - n}) for n in range(16)])
        if not minimal:
            independent += cases("sar", [
                ({"d": n % 16, "flip": f},
                 {"half": (n // 2) % 16, "bits_out": (n % 16) ^ (15 * f)})
                for n in range(-8, 8) for f in (0, 1)
            ])
            # Same combinational binding, first beside the process, then inside it.
            head = "module mixed[ON:bool=true](in c:clock,in r:bit,in d:bit,out q:bit) { "
            branch = "if ON { let v = d } else { let v = !d } "
            clock = "sync rising(c) reset high(r) { "
            end = "drive q = v } }"
            (work/"mixed.xum").write_text(head + branch + clock + end)
            run("mixed.xum", error="inside sync")
            (work/"mixed.xum").write_text(head + clock + branch + end)
            for mode in (0, 1):
                independent += cases("mixed", [
                    ({"r": 1 - d, "d": d}, {"q": d if mode else 1 - d}) for d in (0, 1)
                ], "-P", "ON=true" if mode else "ON=false")
            layout = (work/"unpack.xum").read_text()
            (work/"wrong.xum").write_text(layout.replace("let items = Pair(raw)",
                                                         "let items = unpack(Pair, raw)"))
            run("wrong.xum", error="E_TYPE: unpack requires a concrete record")
            independent += cases("unpack", [
                ({"raw": n}, dict(first_field=n//4, first_item=n % 4, from_record=n, from_array=n))
                for n in range(16)
            ])
            for mode in (1, 2):
                params = ("-P", f"MODE={mode}")
                independent += cases("if", [({"d": d}, {"q": d ^ (mode-1)}) for d in (0, 1)],
                                     *params)
                ir = json.loads(run("if.xum", *params, "--emit", "ir"))
                require({node["op"] for node in ir["nodes"]} ==
                        ({"ref", "!"} if mode == 2 else {"ref"}), ir)
            independent += cases("array_collect", [
                ({"d": n}, {"q": (n % 4) * 4 + n // 4}) for n in range(16)
            ])
        independent += cases("E_TYPE", [
            ({"a": a % 16, "b": b % 16}, {"lt": int(a < b)})
            for a in range(-8, 8) for b in range(-8, 8)
        ])

        names = HERE / "missed" / "reserved.xum"
        (work / "reserved.xum").write_bytes(names.read_bytes())
        run("reserved.xum", error="reserved.xum:2:9: E_NAME: expected an identifier, got low "
            "(reserved word). See 'xumi explain E_NAME'. Try 'low_data'")
        repaired = run("explain", "E_NAME")
        (work / "reserved.xum").write_bytes(repaired)
        independent += cases("reserved", [
            ({"word": n}, {"q": (n % 16) * 16 + n // 16}) for n in range(256)
        ])

        # Integer 0 is not a boolean, even on a build without static if.
        run("parameters.xum", "-P", "HIGH=0", error="5:44: E_PARAM")
        run("parameters.xum", "-P", "INDEX=false", error="E_PARAM")
        run("parameters.xum", "-P", "W=0", error="E_PARAM")
        require(run("explain", "parameters") == (work/"parameters.xum").read_bytes(), "parameters")
        independent += cases("parameters", [({"d": 4}, {"q": 1}), ({"d": 8}, {"q": 0})],
                             "-P", "HIGH=false", "-P", "INDEX=2")

        # A let after next is now legal. A late register still fails.
        order = (HERE/"order.xum").read_text()
        late = order.replace("reg saved: bit = 0\n        next saved = d",
                             "next saved = d\n        reg saved: bit = 0")
        (work/"order.xum").write_text(late)
        run("order.xum", error="order.xum:4:9: E_SYNTAX")
        require(run("explain", "E_SYNTAX") == (work/"E_SYNTAX.xum").read_bytes(), "E_SYNTAX")
        (work/"order.xum").write_text(order)
        independent += replay("order.xum", (HERE/"order.jsonl").read_bytes())

        # The nat parameter now works without changing the source.
        if not minimal:
            (work/"flag.xum").write_bytes((HERE/"flag.xum").read_bytes())
            independent += replay("flag.xum", (HERE/"flag.jsonl").read_bytes())
            independent += cases("flag", [({"d": 1}, {"q": 0})], "-P", "FLAG=1")

        sign = (HERE/"sign.xum").read_text()
        (work/"sign.xum").write_text(sign)
        run("sign.xum", error="sign.xum:2:18: E_TYPE")
        require(run("explain", "E_TYPE") == (work/"E_TYPE.xum").read_bytes(), "E_TYPE")
        (work/"sign.xum").write_text(sign.replace("a < b", "a < as_sint(b)"))
        independent += replay("sign.xum", (HERE/"sign.jsonl").read_bytes())
        print(json.dumps(dict(topics=len(topics), published=published, independent=independent,
                              corrections=5 if minimal else 6, rejected_sources=6 if minimal else 8)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    parser.add_argument("--minimal", action="store_true")
    args = parser.parse_args()
    check(args.compiler.resolve(strict=True), args.static_orc, args.minimal)
