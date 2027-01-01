"""Client for one assigned folder. The host alone reads the scoring artifact."""
import json
from pathlib import Path
import socket
import sys


if __name__ == "__main__":
    query = [Path.cwd().name, *sys.argv[1:]]
    with socket.socket(socket.AF_UNIX) as client:
        client.connect("../public.sock")
        client.sendall(json.dumps(query).encode() + b"\n")
        sys.stdout.buffer.write(client.makefile("rb").read())
