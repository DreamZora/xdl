"""F53. Holding a pending response across a reset pulse with a stopped clock."""
from experiments.stage5.runner import edit
from experiments.stage7a.runner import invoke, success
from experiments.stage8c import FORMATS, ROOT
from experiments.stage8c.simulation import refusal
from experiments.stage91.state.cases import Case
from experiments.stage91.state.__main__ import vectors, verify_trace
from experiments.stage91.state.replay import replay


def reset_mask(work, exe):
    name = "PatchFlow.xum"
    source = (ROOT / "experiments/stage82patch/modified" / name).read_text()
    hidden = "0 0 0 0 000 0"
    pending = "0 0 1 1 101 1"
    events = [
        ((0, 1, 0, 0, 0, 0, 0), hidden),
        ((1, 1, 0, 0, 0, 0, 0), hidden),
        ((0, 0, 1, 5, 1, 1, 0), "1 1 0 0 000 0"),
        ((1, 0, 1, 5, 1, 1, 0), pending),
        ((0, 0, 0, 0, 0, 0, 0), pending),
        ((0, 1, 0, 0, 0, 0, 0), hidden),    # no rising edge
        ((0, 0, 0, 0, 0, 0, 0), pending),   # request still pending
        ((0, 1, 1, 3, 0, 0, 1), hidden),
        ((1, 1, 1, 3, 0, 0, 1), hidden),    # reset wins over refill
        ((0, 0, 0, 0, 0, 0, 0), "1 0 0 0 000 0"),
    ]
    case = Case("pulse", source, "clk rst rd_valid rd_tag:3 rd_error rd_bypass rsp_ready",
                "rd_ready rd_fire rsp_valid rsp_error rsp_tag rsp_bypass", events)
    # Declaring the same pin as a domain reset cannot grant it a second data role.
    invalid = edit(source, "rst: bit @main", "rst: reset")
    invalid = edit(invalid, "reset none", "reset sync high(rst)")
    for declaration in ("full: bit", "tag: uint[3]", "error: bit", "bypass: bit"):
        invalid = edit(invalid, "reg " + declaration, "reg " + declaration + " = 0")
    (work / name).write_text(invalid)
    message = refusal(invoke(work, [exe, name], "--emit", "ir"), "E_RESET")
    (work / name).write_text(source)
    (work / "pulse.jsonl").write_text(vectors(case, True)[0])
    output = success(invoke(work, [exe, name], "--events", "pulse.jsonl", "--known-bits"))
    count = verify_trace(case, output, True)
    for fmt in FORMATS:
        replay(work, case, fmt, success(invoke(work, [exe, name], "--emit", fmt)))
    return dict(events=count, rejected=message, formats=FORMATS)
