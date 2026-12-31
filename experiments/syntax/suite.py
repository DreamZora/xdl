"""The original three-way comparison reads a single frozen corpus, not current examples."""

from . import cases_blink, cases_comb, cases_flow, cases_fsm, cases_seq

GROUPS = (cases_comb, cases_blink, cases_seq, cases_fsm, cases_flow)
VARIANTS = ("next", "clocked", "step")


def corpus():
    from ..example_history import ROOT
    return ROOT / "examples"


def pin_contract(circuit, params):
    """The prototype defines the original ports, clock and state budget, not the DUT."""
    from .frontend import compile_source
    return compile_source((corpus() / circuit / "next.xdl").read_text(), params)


def cases(variants=VARIANTS, *, examples=None):
    root = corpus() if examples is None else examples
    suffix = ".xdl" if examples is None else ".xum"
    sources = {
        variant: {p.parent.name for p in root.glob(f"*/{variant}{suffix}")}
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
