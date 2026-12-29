"""Use the same tape transport, changing only the feed buffer."""
from pathlib import Path
from string import Template

from .oracle import BUFFERS

TEMPLATE = Template(Path(__file__).with_name("tape_punch.xdl.in").read_text())
FAULTS = {
    "drop_on_jam": ("ready_out = gate", "ready_out = permit"),
    "double_punch": ("feed.valid_out & gate", "feed.valid_out & permit"),
    "early_ack": ("ready = feed.ready_in", "ready = feed.ready_in | jam"),
    "wrong_ticket": ("slice(feed.data_out, 16, 7)", "ticket"),
    "live_preview": ("head_word = feed.data_out",
                     "head_word = (gate & offer & feed.valid_out) ? cat(ticket, pattern) : feed.data_out"),
}


def source(stage):
    queue = stage in ("fifo", "sync_fifo")
    return TEMPLATE.substitute(
        stage=stage, family="queues" if queue else "flow",
        depth=f", D = {BUFFERS[stage].capacity}" if queue else "",
        used_port=", out used: uint[3]" if queue else "",
        used_drive="\n        drive used = feed.used" if queue else "",
    )


def inject(original, fault):
    old, new = FAULTS[fault]
    if original.count(old) != 1:
        raise ValueError(f"{fault}: expected one injection point")
    return original.replace(old, new)
