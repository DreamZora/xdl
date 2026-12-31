from xumi_tools.properties import Response, replay


def monitor(command, inputs):
    return replay(command, Response('record_in', 'seen', 1), inputs)
