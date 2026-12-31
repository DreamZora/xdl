"""Compare unmodified and annotated copies using the same candidate program."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import chain, grant, pipe, uart

EXAMPLES = Path(__file__).resolve().parents[3] / "examples"
EMIT = ["ir", "signature", "v", "sv", "rtlil", "gates"]
ATTRS = {
    "BusGrant.xum": "@verified(MODE == 1)",
    "UartTx.xum": "@verified(DIV == 3)",
    pipe.TOP: "@verified(N == 1, W == 1) @verified(N == 3, W == 3)",
    pipe.STAGE: "@verified(W >= 1, W <= 4)",
}


def check(got, wanted):
    if got != wanted:
        raise ValueError(f"{str(got)[:500]} != {str(wanted)[:500]}")


def session(exe, cwd, req):
    run = subprocess.run([exe, "--session-v1"], cwd=cwd, text=True, capture_output=True,
                         input=json.dumps(req) + "\n", timeout=15)
    result = json.loads(run.stdout)
    check(run.stderr, "")
    check(run.returncode, int(not result["ok"]))
    return result


def run_pair(exe, top, params, vectors, *, notices=(), error=None, mutation=None):
    with tempfile.TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        req = dict(version=1, top=top, params=params, sim="vectors.jsonl", emit=EMIT)
        if top == pipe.TOP:
            shutil.copytree(pipe.FIXTURE, cwd, dirs_exist_ok=True)
            req["library_roots"] = ["blocks", "storage"]
        elif top == "UartTx.xum":
            shutil.copy(EXAMPLES / "uart" / top, cwd)
            shutil.copy(EXAMPLES / "fifo2/next.xum", cwd / "Fifo2.xum")
            req["libs"] = ["Fifo2.xum"]
        else:
            shutil.copy(EXAMPLES / "interconnect" / top, cwd)
        if mutation:
            path, old, new = mutation
            text = (cwd / path).read_text()
            check(old in text, True)
            (cwd / path).write_text(text.replace(old, new))

        rows = list(vectors)
        with (cwd / req["sim"]).open("w") as stream:
            for inputs, before, after in rows:
                row = dict(inputs=inputs, expect=after)
                if before is not None:
                    row["before"] = before
                print(json.dumps(row), file=stream)

        plain = session(exe, cwd, req)
        check("notices" in plain, False)
        for name, attribute in ATTRS.items():
            path = cwd / name
            if path.exists():
                text = path.read_text()
                check(" @verified(" in text, False)
                # The opening brace is on a header-only line. Keep body spans stable.
                path.write_text(text.replace(" {", f" {attribute} {{", 1))
        marked = session(exe, cwd, req)

        if error:
            for response in [plain, marked]:
                check(response.get("diagnostic", {}).get("code"), error)
                check("notices" in response, False)
            check(plain["diagnostic"], marked["diagnostic"])
            print(top, params, error)
            return
        for response in [plain, marked]:
            check(response.get("diagnostic"), None)
            check(set(response["artifacts"]), set(EMIT))
            trace = response["trace"]
            check(trace[-1]["status"], "ok")
            check(trace[-1]["samples"], len(rows))
            check([(row["before"], row["after"]) for row in trace[:-1]],
                  [(before, after) for _, before, after in rows])
        for kind in EMIT:
            check(plain["artifacts"][kind], marked["artifacts"][kind])
        check(marked["trace"], plain["trace"])
        observed = marked.get("notices", [])
        check(len(observed), len(notices))
        for notice, (instance, source, values) in zip(observed, notices):
            check(notice["code"], "N_UNVERIFIED_PARAMS")
            check((notice["instance"], notice["source"], notice["parameters"]),
                  (instance, source, values))
            at = notice["at"]
            line = (cwd / source).read_text().splitlines()[at["line"] - 1]
            op = line[at["column"] - 1:at["end_column"] - 1]
            check(op, ">=" if source == pipe.STAGE else "==")
        print(top, params, len(rows), "samples", [x["instance"] for x in observed])


def invalid_metadata(exe):
    # A covered first group and an unmatched comparison in the second group
    # must not hide a misspelled name in a library member.
    with tempfile.TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        shutil.copytree(pipe.FIXTURE, cwd, dirs_exist_ok=True)
        source = cwd / pipe.STAGE
        invalid = ATTRS[pipe.STAGE] + " @verified(W == 7, WIDTH == 3)"
        source.write_text(source.read_text().replace(" {", f" {invalid} {{", 1))
        response = session(exe, cwd, dict(version=1, top=pipe.TOP, emit=EMIT,
                                          library_roots=["blocks", "storage"]))
        check("notices" in response, False)
        diagnostic = response["diagnostic"]
        check(diagnostic["code"], "E_VERIFIED")
        loc = diagnostic["primary"]
        check((loc["file"], loc["line"]), (pipe.STAGE, 2))
        line = source.read_text().splitlines()[loc["line"] - 1]
        check(line[loc["column"] - 1:loc["end_column"] - 1], "WIDTH")
        print(pipe.STAGE, "misspelled parameter", diagnostic["code"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    exe = parser.parse_args().compiler.resolve()
    grant_file, uart_file = "BusGrant.xum", "UartTx.xum"
    run_pair(exe, grant_file, dict(MODE=1), grant(1))
    run_pair(exe, grant_file, dict(MODE=2), grant(2),
             notices=[("BusGrant", grant_file, dict(MODE=2))])
    run_pair(exe, grant_file, dict(MODE=3), grant(1), error="E_CONSTRAINT")
    run_pair(exe, uart_file, dict(DIV=3), uart(3))
    run_pair(exe, uart_file, dict(DIV=2), uart(2),
             notices=[("UartTx", uart_file, dict(DIV=2))])
    run_pair(exe, uart_file, dict(DIV=0), uart(2), error="E_PARAM")
    run_pair(exe, uart_file, dict(DIV=2), uart(2), error="E_TYPE",
             mutation=(uart_file, "W = 8", "W = 7"))

    run_pair(exe, pipe.TOP, dict(N=1, W=1), chain(1, 1))
    run_pair(exe, pipe.TOP, dict(N=3, W=3), chain(3, 3))
    run_pair(exe, pipe.TOP, dict(N=3, W=1), chain(3, 1),
             notices=[("Top", pipe.TOP, dict(N=3, W=1))])
    run_pair(exe, pipe.TOP, dict(N=3, W=6), chain(3, 6), notices=[
        ("Top", pipe.TOP, dict(N=3, W=6)),
        ("Top.u[0]", pipe.STAGE, dict(W=6)),
        ("Top.mirror", pipe.STAGE, dict(W=7)),
    ])
    for mutation, error in [("different_layout", "E_TYPE"), ("wrong_direction", "E_PORT"),
                            ("self_loop", "E_COMB_LOOP"), ("same_width_error", "E_MISMATCH")]:
        run_pair(exe, pipe.TOP, dict(N=3, W=6), chain(3, 6),
                 mutation=pipe.MUTATIONS[mutation], error=error)
    invalid_metadata(exe)


if __name__ == "__main__":
    main()
