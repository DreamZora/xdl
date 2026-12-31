"""Manual declarations, a field-based register and a combined stage."""

from pathlib import Path

from experiments.stage91.composition import FIXTURE, REG, STAGE, TOP, WORD, expected, vectors

HERE = Path(__file__).resolve().parent
SIZES = [(1, 1), (3, 3), (4, 33)]
VARIANTS = {
    "manual": (),
    "fields": (STAGE, REG),
    "merged": (STAGE, TOP),
}


def sources(form):
    files = {str(p.relative_to(FIXTURE)): p.read_text() for p in FIXTURE.rglob("*" + Path(TOP).suffix)}
    for file in VARIANTS[form]:
        files[file] = (HERE / form / Path(file).name).read_text()
    if form == "merged":
        files = {name: text for name, text in files.items() if not name.startswith("storage/")}
    return files


def project(work, compiler, form, n, w):
    for name, text in sources(form).items():
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    roots = ["--library-root", "blocks"]
    if form != "merged":
        roots += ["--library-root", "storage"]
    return [compiler, TOP, *roots, "-P", f"N={n}", "-P", f"W={w}"]
