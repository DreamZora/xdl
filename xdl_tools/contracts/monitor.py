"""Sample registered offers in the domain declared by their valid output."""

from collections import deque
from dataclasses import dataclass

from ..observe import Difference, Point, Stream


@dataclass(frozen=True)
class Contract:
    valid: str
    ready: str
    fields: list[str]
    clear: str | None = None
    order: list[str] | None = None


def binding(signature, contract, mode):
    inputs, outputs = signature["inputs"], signature["outputs"]
    if not isinstance(contract.fields, list) or not contract.fields:
        raise ValueError("select at least one payload field")
    domain = outputs[contract.valid]["domain"]
    clock = signature["domains"][domain]
    if clock["edge"] not in ("rising", "falling"):
        raise ValueError("a single edge is required")
    if mode == "sim" and len(signature["domains"]) != 1:
        raise ValueError("multiple domains need explicit clock events")

    def pin(table, name, *, flag=True):
        port = table[name]
        if port["domain"] != domain or (flag and port["type"] != "bit"):
            raise ValueError(f"{name}: expected {'bit in ' if flag else ''}domain {domain}")
        return port["width"]

    pin(outputs, contract.valid)
    pin(inputs, contract.ready)
    if len(set([contract.valid, *contract.fields])) != len(contract.fields)+1:
        raise ValueError("duplicate valid or payload field")
    for field in contract.fields:
        pin(outputs, field, flag=False)
    if contract.order is not None:
        if not isinstance(contract.order, list) or len(contract.order) != 4:
            raise ValueError("order needs request valid, ready, input tag and output tag")
        offer, accept, tag_in, tag_out = contract.order
        pin(inputs, offer)
        pin(outputs, accept)
        if (pin(inputs, tag_in, flag=False) != pin(outputs, tag_out, flag=False)
                or tag_out not in contract.fields or len({offer, accept, tag_in, tag_out,
                                                          contract.valid, contract.ready}) != 6):
            raise ValueError("order needs distinct pins and matching tags in the payload")
    reset = clock["reset"]
    if reset is None:
        if not contract.clear:
            raise ValueError("reset none needs an explicit synchronous --clear input")
        pin(inputs, contract.clear)
        if contract.clear == contract.ready or contract.clear in (contract.order or []):
            raise ValueError("clear cannot double as a handshake pin")
        reset = dict(mode="data", signal=contract.clear, active_high=True, release_stages=0)
    elif contract.clear is not None or reset["mode"] not in ("sync", "async_sync"):
        raise ValueError("use the declared reset without --clear")
    return dict(domain=domain, clock=clock["clock"], edge=clock["edge"], reset=reset)


class Monitor:
    """Reuse Stream for both the stalled payload and valid after cancellation."""

    def __init__(self, contract):
        self.spec = contract
        self.queue = deque()
        self.count = dict(hold=0, cancel=0, accepted=0, delivered=0, cancelled_ids=0,
                          reset_checks=0, reference_pins=0, unknown_inactive=0)
        self.held = False
        self.stream = self.new_stream()
        self.trigger = None
        self.first = None

    def new_stream(self):
        return Stream(self.spec.valid, self.spec.ready, self.spec.fields)

    def cancel(self, visible):
        self.count["cancel"] += int(bool(visible or self.queue))
        self.count["cancelled_ids"] += len(self.queue)
        self.queue.clear()
        self.held = False

    def observe(self, index, phase, pins, out, reset, expected, edge, row, *, asynchronous=False):
        """index identifies the actual observation, row the input needed to reproduce it."""
        pre = phase == "before"
        point = Point(index, "before" if pre else "after", pins, out, expected, int(reset))
        spec = self.spec
        valid = out[spec.valid]

        def known(name):
            if out[name] is None:
                raise Difference(index, phase, name, "known", None, "unknown")
            return out[name]

        try:
            if asynchronous:
                # Assertion can cancel a stalled item without a selected clock edge.
                self.stream = self.new_stream()
            known(spec.valid)
            for field in spec.fields:
                if valid:
                    known(field)
                elif out[field] is None:
                    self.count["unknown_inactive"] += 1
            if pre and valid and not reset and not pins[spec.ready]:
                self.count["hold"] += 1
            if reset and not pre:
                self.count["reset_checks"] += 1
            delivered = self.stream.step(point)
            if spec.order:
                offer, accept, tag_in, tag_out = spec.order
                if valid and not (reset and not pre):
                    point.expect("unexpected_offer", spec.valid, int(bool(self.queue)))
                    point.expect("order", tag_out, self.queue[0])
            if pre:
                if reset:
                    self.cancel(valid)
                else:
                    self.held = bool(valid and not pins[spec.ready])
                    self.count["delivered"] += delivered
                    if spec.order:
                        if delivered:
                            self.queue.popleft()
                        if pins[offer] and known(accept):
                            self.count["accepted"] += 1
                            self.queue.append(pins[tag_in])
                if self.held:
                    self.trigger = dict(index=index, edge=edge, payload={k: out[k] for k in spec.fields})
                else:
                    self.trigger = None
            for field, want in sorted(expected.items()):
                self.count["reference_pins"] += 1
                if out[field] != want:
                    raise Difference(index, phase, field, want, out[field], "reference")
        except Difference as exc:
            _, _, field, want, got = exc.key
            self.first = dict(index=index, edge=edge, phase=phase, row=row, rule=exc.rule,
                              field=field, expected=want, actual=got, inputs=pins, observed=out)
            if exc.rule == "hold":
                self.first["trigger"] = self.trigger

    def report(self):
        missing = [key for key in ("hold", "cancel") if not self.count[key]]
        if self.first:
            status = "unknown" if self.first["rule"] == "unknown" else "failed"
        elif self.held or self.queue:
            status = "incomplete"
        elif missing:
            status = "uncovered"
        else:
            status = "sampled"
        counts = self.count if self.spec.order else dict(self.count, accepted=None, cancelled_ids=None)
        return dict(status=status, counts=counts, missing=missing, first=self.first,
                    open_hold=self.held, pending_ids=len(self.queue) if self.spec.order else None)


def inspect(signature, spec, mode, requests, trace):
    """Score --sim pairs or use the preceding event only with stable setup pins."""
    bound = binding(signature, spec, mode)
    clock, reset = bound["clock"], bound["reset"]
    asserted = reset["signal"]
    asynchronous = reset["mode"] == "async_sync"
    data = [name for name, pin in signature["inputs"].items() if pin["type"] != "clock"]
    explicit = mode == "events"
    if mode not in ("sim", "events") or not requests or len(requests) != len(trace):
        raise ValueError("expected a nonempty complete trace")
    if asynchronous and not explicit:
        raise ValueError("async reset needs explicit events")
    monitor = Monitor(spec)
    prior = previous = None
    edges = release = 0
    initialized = False
    phases = dict(before=0, after=0, between=0, asynchronous=0)
    for i, (request, result) in enumerate(zip(requests, trace, strict=True), 1):
        pins, after = request["inputs"], result["after"]
        active = pins[asserted] == int(reset["active_high"])
        tick = not explicit or (prior is not None and prior[clock] != pins[clock]
                                and pins[clock] == int(bound["edge"] == "rising"))
        edges += int(tick)
        if asynchronous and active:
            release = reset["release_stages"]
            if initialized:
                monitor.cancel(previous[spec.valid])
            initialized = True
            phase = "asynchronous"
        elif tick:
            if not initialized and not active:
                raise ValueError("first sampled edge must establish reset")
            if initialized:
                if explicit and any(prior[name] != pins[name] for name in data):
                    raise ValueError(f"event {i}: need stable non-clock pins before edge")
                before = previous if explicit else result["before"]
                phases["before"] += 1
                monitor.observe(i-int(explicit), "before", prior if explicit else pins, before,
                                active or release > 0,
                                request.get("before", {}), edges, i)
                if monitor.first:
                    break
            initialized = True
            phase = "after"
        else:
            phase = "between"
        if initialized:
            phases[phase] += 1
            monitor.observe(i, phase, pins, after, (active and (tick or asynchronous)) or release > 0,
                            request.get("expect", {}), edges, i, asynchronous=phase == "asynchronous")
            if monitor.first:
                break
        elif request.get("expect"):
            # Before initialization no protocol assertion is armed. Explicit
            # expected pins are still real observations, including null.
            for field, want in sorted(request["expect"].items()):
                monitor.count["reference_pins"] += 1
                if after[field] != want:
                    monitor.first = dict(index=i, edge=edges, phase="between", row=i,
                                         field=field, rule="reference", expected=want,
                                         actual=after[field], inputs=pins, observed=after)
                    break
            if monitor.first:
                break
        if tick and release and not active:
            release -= 1
        prior, previous = pins, after
    if not initialized and not monitor.first:
        raise ValueError("no reset observation")
    return dict(**monitor.report(), binding=bound, phases=phases, bound=dict(rows=i, edges=edges))
