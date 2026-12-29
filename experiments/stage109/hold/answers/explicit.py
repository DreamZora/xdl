from xdl_tools.verify.formal import interface
from xdl_tools.verify.trials import simulate


def monitor(command, inputs):
    frames = simulate(command, interface(command), inputs)
    pending = []
    triggered = fulfilled = cancelled = 0
    first = None
    for frame in frames:
        if frame.inputs['rst']:
            cancelled += len(pending)
            pending.clear()
            continue
        # A save covers every older batch, including one due on this edge.
        if frame.before['saved']:
            fulfilled += len(pending)
            pending.clear()
        elif pending and frame.step == pending[0] + 3:
            first = dict(triggered_at=pending[0], sample=frame.step, phase='before')
            break
        if frame.before['accepted']:
            triggered += 1
            pending.append(frame.step)
    if first:
        status = 'counterexample'
    elif pending:
        status = 'pending'
    elif not triggered:
        status = 'not_triggered'
    elif not fulfilled:
        status = 'unobserved'
    else:
        status = 'sampled'
    return dict(status=status, first=first, pending=pending, triggered=triggered,
                fulfilled=fulfilled, cancelled=cancelled)
