"""Keep exact 44a source bytes, including CR. Do not use universal newlines."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
FORMATS = ("ir", "netmap", "sv", "v", "rtlil", "gates")
GOOD = ("examples/adder/next.xum", "examples/blink/next.xum", "examples/clocks/level.xum",
        "examples/storage/ram.xum", "examples/imports/Widen.xum")


def cases():
    for label, sep in (("lf", "\n"), ("crlf", "\r\n"), ("cr", "\r"), ("nel", "\x85"),
                       ("ls", "\u2028"), ("ps", "\u2029")):
        text = "module T(in x:bit,out q:bit){ drive q=1 // 注🙂" + sep + " drive q=x\n}"
        if sep.endswith("\n"):
            yield label, text, "E_DUP", "q", "multiple definitions"
        else:
            yield label, text, "E_SYNTAX", sep, "LF or CRLF"
    for label, body, word in (("missing", "let a =\n drive q=x", "drive"),
                              ("bare", "drive q=next", "next"),
                              ("member", "drive q=let.pin", "let"),
                              ("call", "drive q=if(x)", "if"),
                              ("nested", "let a = x & (x ? x : reg)", "reg")):
        yield label, "module T(in x:bit,out q:bit){ "+body+" }", "E_SYNTAX", word, "expression"
    yield "width", "module T(in x:uint[clock]){}", "E_SYNTAX", "clock", "expression"
    yield "reg", "module T(in x:bit){ reg r:bit=0 }", "E_CLOCK", "reg", "sync block"
    yield "domain", "module T(in x:bit @a @b){}", "E_TIMING_ATTRIBUTE", "b", "domain"
    yield "output", "module T(out q:clock){}", "E_SYNTAX", "clock", "bit or uint"
    yield "input", "module T(in x:data){}", "E_SYNTAX", "data", "clock"
    yield "late", ("module T(in c:clock,in x:bit @d){ domain d=rising(c) reset none\n"
                   "sync d { let y=x\nreg r:bit next r=y } }"), "E_SYNTAX", "reg", "before let at 2:10"


def measure(exe):
    report = {"compiler": hashlib.sha256(exe.read_bytes()).hexdigest(), "cases": {}, "outputs": {}}
    for path in GOOD:
        for fmt in FORMATS:
            out = subprocess.check_output([exe, path, "--emit", fmt], timeout=20)
            if not out:
                raise ValueError((path, fmt))
            report["outputs"][path+"/"+fmt] = hashlib.sha256(out).hexdigest()
    with TemporaryDirectory() as temp:
        for name, source, *_ in cases():
            path = Path(temp)/"T.xum"
            path.write_bytes(source.encode())
            proc = subprocess.run([exe, path.name, "--emit", "ir"], capture_output=True, cwd=temp, timeout=20)
            if proc.returncode == 0 and not proc.stderr:
                json.loads(proc.stdout)
                record = dict(accepted=True)
            elif proc.returncode == 1 and not proc.stdout:
                match = re.fullmatch(r"T.xum:(\d+):(\d+): (E_\w+): (.+) \(end column (\d+)\)\n",
                                     proc.stderr.decode())
                if not match:
                    raise ValueError(proc.stderr)
                row, col, code, message, end = match.groups()
                record = dict(code=code, message=message, row=int(row), column=int(col), end=int(end))
            else:
                raise ValueError((name, proc.returncode, proc.stderr))
            report["cases"][name] = dict(source=hashlib.sha256(source.encode()).hexdigest(), **record)
    return report


def check(after, before):
    if before["outputs"] != after["outputs"] or before["cases"].keys() != after["cases"].keys():
        raise ValueError("positive corpus or negative inventory changed")
    for name, source, code, token, hint in cases():
        row = after["cases"][name]
        prefix = source[:source.rindex(token)]
        line = prefix.count("\n")+1
        column = len(prefix.rpartition("\n")[-1])+1
        expected = dict(source=hashlib.sha256(source.encode()).hexdigest(),
                        row=line, column=column, end=column+len(token), code=code)
        if (before["cases"][name]["source"] != expected["source"]
                or any(row.get(key) != value for key, value in expected.items())
                or hint not in row["message"]):
            raise ValueError((name, expected, hint, row))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--baseline", action="store_true", help="capture original failures")
    args = parser.parse_args()
    result = measure(args.compiler.resolve(strict=True))
    if not args.baseline:
        check(result, json.loads((HERE/"before.json").read_bytes()))
    print(json.dumps(result, indent=2))
