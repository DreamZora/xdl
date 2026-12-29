def check(rows):
    """Rows: [(inputs, before)]. Return the alarm count and first missed deadline."""
    alarms = 0
    first = None
    pending = []
    previous_hot = None
    tick = 0
    for sample, (inputs, before) in enumerate(rows, 1):
        if inputs["rst"] or inputs["service"]:
            pending.clear()
            previous_hot = None
            continue
        if not inputs["enabled"]:
            continue
        tick += 1
        if previous_hot == 0 and before["hot"] and inputs["armed"]:
            alarms += 1
            pending.append(tick + 2)
        previous_hot = before["hot"]
        if before["lamp"]:
            pending.clear()
        elif pending and tick == pending[0]:
            if first is None:
                first = sample
            pending.pop(0)
    return alarms, first
