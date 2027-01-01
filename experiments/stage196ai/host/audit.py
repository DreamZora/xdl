"""Reject corruptions of the actual preflight material before permitting dispatch."""
from ...stage183ai.host import encode, envelope
from . import protocol, transport


def audit(public, report):
    packets = public["packets"]
    first, second = packets[:2]
    rejected = []

    def expect(name, check, *args):
        try:
            check(*args)
        except ValueError as exc:
            rejected.append(dict(name=name, reason=str(exc)))
        else:
            raise ValueError(f"accepted invalid input: {name}")

    def altered(rows):
        protocol.packets(encode(dict(public, packets=rows)))

    expect("duplicate", altered, [first, first, *packets[2:]])
    expect("omitted", altered, packets[:-1])
    expect("pair_drift", altered, [first, dict(second, prompt=second["prompt"] + " "), *packets[2:]])
    expect("leak", altered, [dict(first, context=second["context"]), *packets[1:]])
    expect("missing_context", altered, [first, dict(second, context=""), *packets[2:]])
    expect("outside_project", transport.check_files, {"../invalid": ""})
    identity = {k: public[k] for k in ("revision", "prepare")}
    item = dict(id=first["id"], number=1, files=first["start"])
    payload = envelope(identity, [(item, None)])
    expect("wrong_revision", transport.decode, payload, "")
    expect("truncated", transport.decode, payload[:-4], identity["revision"])
    mutant = report["tasks"][first["task"]]["mutant"]
    hidden = dict(mutant["independent"], ok=True)
    expect("promoted_mutant", protocol.check_score, dict(mutant, independent=hidden))
    return rejected
