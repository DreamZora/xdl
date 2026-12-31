"""Audit definite bits against all binary completions and the HDL's bitwise model."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from ..narrow_fix import BEFORE, CURRENT
from ..narrow_fix.__main__ import check
from ..narrow_fix.levels import events, patterns, reference, write_bench
from ..stage5.runner import edit
from ..stage7a.runner import invoke
from ..stage7d.measure import digest
from ..stage13.cases import narrow
from ..stage13.hardware import FORMATS
from ..stage13.replay import trial
from . import WIDTHS


def exact(word, n):
    """Partition completions by sign and whether any other high bit differs."""
    possibilities = []
    for sign, other in (("0", "1"), ("1", "0")):
        if word[0] == other:
            continue
        head = word[1:len(word)-n+1]
        if other not in head:
            possibilities.append(sign+word[1-n:]+"0")
        if set(head) != {sign}:
            possibilities.append(sign+other*(n-1)+"1")
    return "".join(col[0] if len(set(col)) == 1 and col[0] in "01" else "x"
                   for col in zip(*possibilities, strict=True))


def losses(words, n):
    lost = Counter()
    first = None
    for word in words:
        output = reference(word, n)
        actual = (output["saturated"] + output["clipped"]).replace("z", "x")
        want = exact(word, n)
        for i, (got, bit) in enumerate(zip(actual, want, strict=True)):
            if bit != got:
                require(got == "x" and i < n, f"incorrect known bit or flag: {word} {i}")
                lost["bits"] += 1
                if first is None:
                    first = [word, actual, want]
        if want != actual:
            lost["words"] += 1
    return dict(first=first, **lost)


def limits(compiler, orc):
    data = dict(cases={}, refusals={})
    for w, n in (*WIDTHS, (3, 2), (4, 2), (129, 128)):
        with TemporaryDirectory() as folder:
            work = Path(folder)
            case = narrow(w, n)
            words = patterns(w)
            expected = write_bench(work, w, n, words)
            before, after = [check(work, compiler, orc, case, old, words, expected) for old in (True, False)]
            for fmt in FORMATS:
                for key, change in (("combinational", 3), ("depth", 2), ("flops", 0)):
                    require(after[fmt][key] == before[fmt][key] - (change if w == n+1 else 0), case.key)
            data["cases"][case.key] = dict(before=before, after=after, known=len(case.vectors),
                levels=len(words), conservative=losses(words,n), vectors=digest(work/"vectors.jsonl"),
                inputs=digest(work/"inputs.mem"), events=digest(work/"events.jsonl"))
            print(case.key, "checked", flush=True)
    with TemporaryDirectory() as folder:
        work = Path(folder)
        (work/"XNarrow.xdl").write_bytes(CURRENT.read_bytes())
        for w, n in ((9, 0), (9, 1), (9, 9), (9, 10), (0, 2)):
            err = invoke(work, [compiler, "XNarrow.xdl", "-P", f"W={w}", "-P", f"N={n}"], "--emit", "ir")
            code = "E_CONSTRAINT" if n and w else "E_PARAM"
            require(err.returncode == 1 and not err.stdout and code in err.stderr, err.stderr)
            data["refusals"][f"{w}/{n}"] = err.stderr.strip()
        (work/"XNarrow.xdl").write_text(edit(BEFORE.read_text(), "(head != 0) & (head != ones)",
             "slice(data_in, W - 1, N) != slice(data_in, W - 2, N - 1)"))
        events(work, compiler, 4, 2, ["0x10"], mutant=True)
        data["adjacent"] = dict(word="0x10", wanted="01 1", mutant="xx x")
    data["truncation"] = trial(compiler, orc, False, narrow(9, 8), True)
    return data
