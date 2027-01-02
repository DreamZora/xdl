"""Separate terminal-driven control modes and explicit package-level electrical options."""
import json

CONTROL = ("fall", "negative_enable", "negative_reset", "sync", "preset")
CONFIG = {f"c{i:02d}": tuple(s for j, s in enumerate(CONTROL) if i >> j & 1)
          for i in range(32)}
CONFIG["undo"] = ()
OUTPUT = ("drive4", "fast", "pull_led")
INPUT = ("float_clock", "float_key", "schmitt_clock", "schmitt_key")
BOARDS = dict(default=(), output_pads=OUTPUT, both_inputs=INPUT,
              alternate=("drive12", "fast", "schmitt_key"), combined=OUTPUT+INPUT, restore=())
JOINED = CONTROL+OUTPUT+INPUT
ALL = CONFIG | BOARDS | {"mixed": JOINED}
PORTS = dict(clk="34", rst="local_reset", enable="terminal", data="next_lamp", led="23")


def literal(value):
    if isinstance(value, dict):
        return "{" + ",".join(f"{key}={literal(v)}" for key, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(literal, value)) + "]"
    return json.dumps(value)


def declaration(table):
    return "".join(key+"="+literal(value)+"\n" for key, value in table.items())
