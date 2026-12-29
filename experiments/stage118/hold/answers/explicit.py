from xdl_tools.verify.formal import interface
from xdl_tools.verify.trials import simulate


def monitor(command, inputs):
    pending = []
    accepted = delivered = cancelled = peak = 0
    first = None
    for frame in simulate(command, interface(command), inputs):
        pins = frame.inputs
        if pins["rst"] or pins["purge"]:
            cancelled += len(pending)
            pending.clear()
            continue
        if pins["printed"] and frame.before["final_copy"]:
            expected = pending[0] if pending else None
            if pins["ticket"] != expected:
                first = dict(sample=frame.step, phase="before", expected=expected,
                             actual=pins["ticket"])
                break
            pending.pop(0)
            delivered += 1
        if pins["submit"] and frame.before["available"]:
            pending.append(frame.before["issued"])
            accepted += 1
            peak = max(peak, len(pending))

    if first:
        status = "counterexample"
    elif pending:
        status = "pending"
    elif not accepted:
        status = "not_triggered"
    elif not delivered:
        status = "unobserved"
    else:
        status = "sampled"
    return dict(status=status, accepted=accepted, delivered=delivered, first=first,
                pending=pending, cancelled=cancelled, peak=peak)
