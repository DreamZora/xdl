from xdl_tools.properties import Ordered, replay


def monitor(command, inputs):
    rule = Ordered(
        "issued", "ticket",
        accept=["submit", "available"],
        deliver=["printed", "final_copy"],
        cancel="purge",
    )
    return replay(command, rule, inputs)
