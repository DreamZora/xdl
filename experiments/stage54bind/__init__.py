"""Whole-design controls, independent of leaf-level binding verification."""
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXAMPLE = ROOT / "examples/stage54bind"
LOCAL = EXAMPLE / "local"
ICE = ROOT / "extensions/ice40/register"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def run(*command, cwd=ROOT, error=None):
    child = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=60)
    if error:
        require(child.returncode and error in child.stderr and "Traceback" not in child.stderr,
                f"expected {error}, got {child.returncode} {child.stderr}")
        return child.stderr
    else:
        require(not child.returncode, f"{command} returned {child.returncode}\n{child.stderr}")
    return child.stdout


def stimuli():
    """Load both states before each probe. Complement control cases across lanes."""
    vectors = []
    for case in range(16):
        old, rst, en, data = (case >> bit & 1 for bit in (3, 2, 1, 0))
        for controls in ((1, 1, 1, 0, 0), (0, 1, 1, old, 1-old),
                         (rst, en, 1-en, data, 1-data)):
            i = len(vectors)
            vectors.append(dict(zip(("rst", "en_l", "en_r", "d_l", "d_r"), controls),
                                a=(255-29*i) % 256, b=(255+37*i) % 256))
    return vectors


def predict(vectors, *, direct=False):
    """Direct E masks reset. Logical reset overrides E on every rising edge."""
    state = [0, 0]
    result = []
    for i, v in enumerate(vectors):
        def outputs():
            return dict(q_l=state[0], q_r=state[1], grant=int(state == [1, 0]),
                        product=v["a"] * v["b"])
        before = outputs() if i else None
        for index, side in enumerate("lr"):
            if v["en_"+side]:
                state[index] = v["d_"+side]
            if v["rst"] and (not direct or v["en_"+side]):
                state[index] = 0
        result.append(dict(sample=i+1, before=before, after=outputs()))
    return result


def controls(rows):
    """Decode each lane's actual pre-state back into the common 9b case number."""
    inputs = stimuli()
    expected = predict(inputs)
    require(len(rows) == len(expected), "incomplete trajectory")
    scores = {}
    for side in "lr":
        seen, wrong = [], []
        q = "q_"+side
        for i in range(2, len(rows), 3):
            v = inputs[i]
            case = 8*rows[i]["before"][q] + 4*v["rst"] + 2*v["en_"+side] + v["d_"+side]
            seen.append(case)
            if rows[i]["after"][q] != expected[i]["after"][q]:
                wrong.append(case)
        require(sorted(seen) == list(range(16)), f"incomplete {side}: {seen}")
        scores[side] = dict(matched=16-len(wrong), mismatches=sorted(wrong))
    return scores


def simulate(work, top, rtl, *models, direct=False):
    vectors = stimuli()
    packed = []
    for v in vectors:
        controls_word = sum(v[k] << bit for bit, k in enumerate(("d_r", "d_l", "en_r", "en_l", "rst")))
        packed.append(f'{controls_word:02x}{v["a"]:02x}{v["b"]:02x}\n')
    (work/"vectors.hex").write_text("".join(packed))
    run("iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", f"-DXUMI_BIND_DUT={top}",
        "-s", "Test", "-o", "sim", *models, rtl, HERE/"bench.sv", cwd=work)
    lines = run("vvp", "sim", cwd=work).splitlines()
    rows = []
    expected = predict(vectors, direct=direct)
    require(len(lines) == 2*len(vectors)-1, f"{rtl}: missing samples or unexpected simulator output")
    for i, row in enumerate(expected):
        actual = dict(sample=i+1, before=None)
        for phase, point in enumerate(("before", "after")):
            if row[point] is None:
                continue
            at, edge, left, right, grant, product = map(int, lines[2*i+phase-1].split())
            require((at, edge) == (i, phase), f"{rtl}: sample {i} {point}")
            actual[point] = dict(q_l=left, q_r=right, grant=grant, product=product)
        require(actual == row, f"{rtl}: expected {row}, got {actual}")
        rows.append(actual)
    return controls(rows)


def baseline(work, compiler, source, local):
    """No extension manifest or external model is passed to the compiler."""
    top = source.stem
    command = compiler, source, "--library", f"local.cells.logic={local/'Logic.xum'}"
    inputs = stimuli()
    expected = predict(inputs)
    stimulus = work/"vectors.jsonl"
    stimulus.write_text("".join(json.dumps(dict(inputs=v, expect=e["after"]))+"\n"
                                for v, e in zip(inputs, expected)))
    observed = [json.loads(line) for line in run(*command, "--sim", stimulus,
                                                "--batch-size", "7").splitlines()]
    summary = observed.pop()
    require(summary == dict(checked=48, samples=48, engine="interpreter", status="ok"), str(summary))
    require(observed == expected, f"{top}: Xumi interpreter mismatch")
    rtl = work/"ordinary.v"
    rtl.write_text(run(*command, "--emit", "v"))
    return dict(interpreter=summary, original=simulate(work, top, rtl))
