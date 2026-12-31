from xumi_tools.properties import Ordered, replay


def monitor(command, inputs):
    rule = Ordered("number", "ticket", accept="submit", deliver="printed")
    return replay(command, rule, inputs)
