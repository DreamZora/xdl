"""Inventory of the shared syntax comparison, excluding separate event benches."""

from . import cases_blink, cases_comb, cases_flow, cases_fsm, cases_seq
from .verify_rtl import ROOT

GROUPS = (cases_comb, cases_blink, cases_seq, cases_fsm, cases_flow)
VARIANTS = ("next", "clocked", "step")


def cases(variants=VARIANTS):
    sources = {
        variant: {p.parent.name for p in (ROOT / "examples").glob(f"*/{variant}.xdl")}
        for variant in variants
    }
    defaults, seen = set(), set()
    for group in GROUPS:
        for name, params, vectors in group.cases():
            key = name, tuple(sorted(params.items()))
            if key in seen or not vectors:
                raise SystemExit(f"duplicate or empty case: {name} {params}")
            seen.add(key)
            if not params:
                defaults.add(name)
            yield name, params, vectors
    if not seen:
        raise SystemExit("empty syntax comparison")
    for variant, names in sources.items():
        if names != defaults:
            raise SystemExit(f"{variant}: missing default cases {sorted(names - defaults)}, "
                             f"missing sources {sorted(defaults - names)}")
