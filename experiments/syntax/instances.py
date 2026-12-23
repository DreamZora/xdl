"""Named instance parameters bind in the caller before looking up child ports."""

from .design import Instance


def arguments(p):
    params = {}
    if p.eat("["):
        while True:
            at = p.here
            name = p.name()
            if name in params:
                at.error("E_DUP", f"duplicate parameter {name}")
            p.need("=")
            params[name] = p.constant()
            if not p.eat(","):
                break
        p.need("]")
    return params


def controls(signature, parent, at):
    """A sequential instance must use the enclosing domain's exact contract."""
    if signature.latch or len(signature.domains) > 1:
        at.error("E_DOMAIN", "instance requires a combinational or single-edge-domain module")
    if not signature.domains:
        return {}
    _, child = signature.domains[0]
    if parent is None or child.edge != parent.edge:
        at.error("E_CLOCK", f"{signature.name} requires an enclosing {child.edge} clock")
    if (bool(parent.reset), parent.active_high, parent.async_sync) != (
            bool(child.reset), child.active_high, child.async_sync):
        at.error("E_RESET", f"{signature.name} reset must match the enclosing domain")
    if child.async_sync:
        at.error("E_RESET", "sharing an asynchronous release chain across instances is unsupported")
    pins = {child.clock: parent.clock}
    if child.reset:
        pins[child.reset] = parent.reset
    return pins


def parse_instance(p):
    at = p.here
    name = p.name(declare=True)
    p.need("=")
    child = p.name()
    args = arguments(p)
    if p.resolve is None:
        at.error("E_MODULE", f"provide {child} as a project source with --lib")
    sig = p.resolve(name, child, args, at)
    try:
        bind(p, name, at, sig)
    except ValueError as exc:
        raise ValueError(f"{exc} at {p.path}.{name} -> {sig.symbol}") from None


def bind(p, name, at, sig):
    d = p.design
    pins = controls(sig, d.domains.get(p.domain), at)
    ports = {port.name: port for port in sig.inputs}
    inputs, bound = {}, set()
    p.need("(")
    while p.here.text != ")":
        site = p.here
        formal = p.name()
        if formal not in ports:
            site.error("E_PORT", f"{sig.name} has no input {formal}")
        if formal in bound:
            site.error("E_DUP", f"duplicate binding of {name}.{formal}")
        bound.add(formal)
        p.need("=")
        port = ports[formal]
        actual = p.here
        if formal in pins:
            if p.name() != pins[formal]:
                code = "E_CLOCK" if port.kind == "clock" else "E_RESET"
                actual.error(code, f"{name}.{formal} must bind to {pins[formal]}")
        elif port.kind in ("clock", "reset") or port.domain == "async":
            actual.error("E_DOMAIN", f"unsupported unbound control or asynchronous pin {name}.{formal}")
        else:
            try:
                inputs[formal] = p.typed(port.kind)
            except ValueError as exc:
                raise ValueError(f"{exc} binding {name}.{formal} to {sig.symbol} "
                                 f"(port at {port.at.line}:{port.at.column})") from None
        if not p.eat(","):
            break
    p.need(")")
    if bound != ports.keys():
        at.error("E_PORT", f"{name} missing inputs {sorted(ports.keys() - bound)}")
    d.instances[name] = Instance(sig, at, pins, inputs)
    if p.domain is not None:
        d.owners[name] = p.domain
    for port in sig.outputs:
        result = f"{name}.{port.name}"
        p.readable[result] = port.kind
        if p.domain is not None:
            d.owners[result] = p.domain
