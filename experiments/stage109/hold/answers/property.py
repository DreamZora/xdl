from xdl_tools.properties import Response, replay


def monitor(command, inputs):
    return replay(command, Response('accepted', 'saved', 3), inputs)
