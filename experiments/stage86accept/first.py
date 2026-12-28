"""First independent answer to the sealed SerialPort task. Run on a copy."""

from pathlib import Path


def edit(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError(f"expected exactly one occurrence of {old!r}")
    return source.replace(old, new)


def answer(project: Path) -> dict[str, str]:
    """Return complete changed sources against the initial design."""
    result = {}

    def change(path, *pairs):
        source = (project / path).read_text()
        for old, new in pairs:
            source = edit(source, old, new)
        result[path] = source

    service = ("in tick: bit,", "in tick: bit, in service: bit,")
    policy = ("in b: bit,", "in b: bit, in service: bit,")
    change("SerialPort.xdl", service,
           ("byte_b = byte_b)", "byte_b = byte_b, service = service)"),
           ("tick = tick,", "tick = tick, service = service,"))
    change("arb/PickCommand.xdl",
           ("in byte_b: uint[8],", "in byte_b: uint[8], in service: bit,"),
           ("b = request_b)", "b = request_b, service = service)"))
    change("arb/policy/Arbitrate.xdl", policy,
           ("a = a, b = b)", "a = a, b = b, service = service)"))
    change("arb/policy/ResolveTie.xdl", policy,
           ("b & !a", "b & (!a | service)"))
    change("tx/SendCommand.xdl", service,
           ("inst packet = WireFormat.Encode(payload = payload)",
            "let odd = service & (source_id == 2)\n"
            "        inst packet = WireFormat.Encode(payload = payload, odd = odd)"))
    change("tx/format/Encode.xdl",
           ("in payload: uint[8],", "in payload: uint[8], in odd: bit,"),
           ("parity.p", "parity.p ^ odd"))
    return result
