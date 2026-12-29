def check(rows):
    """Rows: [(inputs, before)]. Return the alarm count and first missed deadline."""
    alarms = 0
    first = None
    pending = []
    for sample, (inputs, before) in enumerate(rows, 1):
        if inputs["rst"]:
            pending.clear()
            continue
        if before["hot"]:
            alarms += 1
            pending.append(sample)
        if before["lamp"]:
            pending.clear()
        if pending and sample == pending[0] + 1:
            if first is None:
                first = sample
            pending.pop(0)
    return alarms, first
