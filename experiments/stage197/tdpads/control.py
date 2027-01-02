"""Drive each polarity and reset control through the normal Xumi register interface."""
import json


def design(names):
    edge = "falling" if "fall" in names else "rising"
    mode = "sync" if "sync" in names else "async"
    level = "low" if "negative_reset" in names else "high"
    gate = "!enable" if "negative_enable" in names else "enable"
    preset = int("preset" in names)
    return f"""module pad_cell(in clk: clock, in rst: reset, in enable: bit @ctr,
                in data: bit @ctr, out led: bit @ctr) {{
    domain ctr = {edge}(clk) reset {mode} {level}(rst)
    sync ctr {{
        reg held: bit = {preset}
        next held = {gate} ? data : held
        drive led = held
    }}
}}
"""


def stimuli(names):
    idle = int("fall" in names)
    rst_idle = int("negative_reset" in names)
    ce_idle = int("negative_enable" in names)
    preset = int("preset" in names)
    # Establish both reset values, hold the opposite state with CE off,
    # then assert reset at a stopped clock and finally with CE disabled.
    opposite = 1 - preset
    stopped = opposite if "sync" in names else preset
    pulses = [
        (0,1,0,opposite,None), (1,1,0,opposite,preset),
        (0,0,1,opposite,preset), (1,0,1,opposite,opposite),
        (0,0,0,preset,opposite), (1,0,0,preset,opposite),
        (1,1,0,opposite,stopped), (0,1,1,opposite,stopped),
        (1,1,1,opposite,preset), (0,0,1,opposite,preset),
        (1,0,1,opposite,opposite), (0,1,0,opposite,stopped),
        (1,1,0,opposite,preset),
    ]
    rows = []
    for clock, reset, enable, data, led in pulses:
        row = dict(inputs=dict(clk=clock ^ idle, rst=reset ^ rst_idle, enable=enable ^ ce_idle, data=data))
        if led is not None:
            row["expect"] = {"led": led}
        rows.append(row)
    return "".join(json.dumps(row)+"\n" for row in rows)
