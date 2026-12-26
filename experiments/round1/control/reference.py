"""Reference task lifecycle, deliberately independent of hardware registers."""
from itertools import product

INPUTS = dict(rst=1, config_write=1, start=1, clear_status=1, issue_last=1,
              response=1, response_error=1, config_data=8)
OUTPUTS = dict(launched=1, busy=1, waiting=1, staged=8, active=8, done=1, failed=1)


def cycle(**updates):
    return dict.fromkeys(INPUTS, 0) | updates


RESET = cycle(rst=1)
CONFIG = cycle(config_write=1, config_data=0x3A)
START = cycle(start=1)
ISSUE = cycle(issue_last=1)
SUCCESS = cycle(response=1)
FAILURE = cycle(response=1, response_error=1)


def directed():
    return [
        RESET, CONFIG, cycle(start=1, config_write=1, config_data=0xB5),
        cycle(start=1), cycle(config_write=1, config_data=0xC1), SUCCESS,
        ISSUE, cycle(), cycle(start=1, clear_status=1, response=1),
        cycle(), START, cycle(issue_last=1, response=1), FAILURE,
        cycle(), cycle(clear_status=1), START, ISSUE,
        cycle(rst=1, response=1, config_write=1, config_data=0xFF, start=1),
        SUCCESS, START, ISSUE, SUCCESS, cycle(clear_status=1),
    ]


# Prefixes end in distinct observable control states. Data is held apart
# from control so the sweep can cover all binary control inputs in each.
PREFIXES = {
    "idle": (),
    "launch": (START,),
    "running": (START, cycle()),
    "waiting": (START, ISSUE),
    "success": (START, ISSUE, SUCCESS),
    "failure": (START, ISSUE, FAILURE),
}


def stimuli():
    yield from directed()
    for prefix in PREFIXES.values():
        for controls in product((0, 1), repeat=len(INPUTS)-1):
            yield RESET
            yield CONFIG
            yield from prefix
            yield dict(zip(INPUTS, (*controls, 0xA5), strict=True))
    yield RESET


def suite():
    rows = []
    mode = "idle"
    staged = active = starts = completed = failed = canceled = rejected = 0
    previous = dict.fromkeys(OUTPUTS, 0)
    for pins in stimuli():
        launched = False
        if pins["rst"]:
            canceled += previous["busy"]
            mode = "idle"
            staged = active = 0
        else:
            if pins["start"] and previous["busy"]:
                rejected += 1
            if mode == "running":
                if pins["issue_last"]:
                    mode = "waiting"
            elif mode == "waiting":
                if pins["response"]:
                    if pins["response_error"]:
                        mode = "failure"
                        failed += 1
                    else:
                        mode = "success"
                        completed += 1
            elif pins["start"]:
                mode = "running"
                active = staged
                launched = True
                starts += 1
            elif pins["clear_status"]:
                mode = "idle"
            if pins["config_write"]:
                staged = pins["config_data"]
        current = dict(launched=int(launched), busy=int(mode in ("running", "waiting")),
                       waiting=int(mode == "waiting"), staged=staged, active=active,
                       done=int(mode == "success"), failed=int(mode == "failure"))
        rows.append((pins, current.copy(), previous))
        previous = current
    if starts != completed + failed + canceled:
        raise ValueError("unaccounted tasks")
    return rows, dict(starts=starts, completed=completed, failed=failed, canceled=canceled,
                      rejected=rejected, control_states=len(PREFIXES),
                      combinations_per_state=2**(len(INPUTS)-1))
