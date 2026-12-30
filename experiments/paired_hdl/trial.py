"""Run only from the assigned packet folder. No hidden checks on this connection."""
import json
from pathlib import Path
import socket
import sys


def invoke(args):
    request = json.dumps([Path.cwd().name, *args]).encode() + b"\n"
    with socket.socket(socket.AF_UNIX) as client:
        client.connect("../public.sock")
        client.sendall(request)
        sys.stdout.buffer.write(client.makefile("rb").read())


if __name__ == "__main__":
    invoke(sys.argv[1:])
