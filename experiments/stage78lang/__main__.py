"""Run 78 language differential probes with explicit candidate and stdlib paths."""
from argparse import ArgumentParser
import json
from pathlib import Path
from shutil import which

from . import HERE, OLD, WIDTHS, require
from .replay import call, digest, run

RC1 = "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a"
LIB_FILES = ("std/bits.xdl", "std/XFirstOne.xdl", "trial/XMaskMerge.xdl")
BAD = {
    "capture": ("sar(x, k)", "sar(data, k)", "17:34: E_NAME"),
    "narrow": ("moved: uint[W]", "moved: uint[W - 1]", "17:34: E_TYPE"),
    "return": ("m: Mode) -> Record", "m: Mode) -> Mode", "18:16: E_TYPE"),
    "identity": ("m : Mode.Final", "m : Twin.Final", "13:24: E_TYPE"),
}
FAULTS = {
    "sign": ("smul(", "umul(", "product", 4, "000001", "110001"),
    "shift": ("sar(", "shr(", "shifted", 4, "111", "000"),
    "swap": ("use_new ? m : Mode.Final", "use_new ? Mode.Final : m",
             "packed_word", 8, "110000", "100000"),
}


def reject(compiler, out):
    work = out/"bad"
    work.mkdir()
    result = {}
    for name, (before, after, diag) in BAD.items():
        text = (HERE/"Compose.xdl").read_text()
        require(text.count(before) == 1, name)
        if name == "identity":
            text = text.replace("struct Record", "enum Twin { First, Next, Final }\n    struct Record")
        path = work/"Compose.xdl"
        path.write_text(text.replace(before, after))
        error = call(work, compiler, path.name, "--emit", "ir", fails=True)
        require(error.startswith(f"Compose.xdl:{diag}:"), (name, error))
        result[name] = error
    return result


def identity(compiler, library):
    return dict(compiler=digest(compiler), library={key: digest(library/key) for key in LIB_FILES},
                tools={tool: digest(Path(which(tool))) for tool in ("iverilog", "vvp")})


def execute(compiler, library, out):
    identity_before = identity(compiler, library)
    out.mkdir(parents=True)
    cases = {}
    for name in ("Compose", "Masked"):
        for w in WIDTHS:
            key = f"{name}-{w}"
            cases[key] = run(out/key, compiler, name, w, library)
    mutants = {}
    for name, (before, after, pin, event, want, got) in FAULTS.items():
        data = run(out/name, compiler, "Compose", 3, edit=(before, after))
        diff = data["differences"][pin]
        require((diff["first"], diff["expected"], diff["observed"]) == (event, want, got),
                (name, diff))
        mutants[name] = data
    rejected = reject(compiler, out)
    require(identity(compiler, library) == identity_before, "input changed")
    return dict(identity=identity_before, rejected=rejected, cases=cases, mutants=mutants)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--library-root", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--expect-rc1", action="store_true", help="expect the pinned RC1 mask error")
    parser.add_argument("--compare", type=Path, help="compare the complete report including input identities")
    args = parser.parse_args()
    out = args.out.resolve()
    report = execute(args.compiler.resolve(strict=True), args.library_root.resolve(strict=True), out)
    (out/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    failed = {key for key, data in report["cases"].items() if data["status"] != "passed"}
    if args.expect_rc1:
        ids = report["identity"]
        require(ids["compiler"] == RC1 and ids["library"]["trial/XMaskMerge.xdl"] == OLD and
                failed == {f"Masked-{w}" for w in WIDTHS}, "expected pinned RC1 mask failures")
    else:
        require(not failed, f"mask contract failed, inspect {out/'results.json'}")
    if args.compare:
        require(json.loads(args.compare.read_bytes()) == report, "changed archive")
    print(len(report["cases"]), "cases,", len(failed), "contract failures,",
          len(FAULTS), "mutants detected,", len(BAD), "frontend rejections")


if __name__ == "__main__":
    main()
