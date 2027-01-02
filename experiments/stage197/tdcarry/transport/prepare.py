"""Reframe an existing device description without reading any prior image."""
import json
from pathlib import Path
import tomllib

from frames import check


def main():
    original = Path("/device.toml").read_text()
    model = tomllib.loads(original)
    check(model["revision"] == "joined-expanded-1" and model["bits"] == 1_259*488*8,
          "expected the expanded divider window")
    lines = original.splitlines(keepends=True)
    check(sum(line.startswith("recipe=") for line in lines) == 1, "old recipe")
    base = "".join(line for line in lines if not line.startswith("recipe="))
    recipe = Path("/recipe.toml").read_text()
    for name, hex_code in json.loads(Path("/tags.json").read_bytes()).items():
        tag = bytes.fromhex(hex_code)
        patch = recipe.replace(f"{int.from_bytes(b'XUMI', 'big'):032b}", f"{int.from_bytes(tag,'big'):032b}")
        patch = patch.replace("0x58,0x55,0x4d,0x49", ",".join(map(str, tag)))
        text = base + patch
        part = tomllib.loads(text)
        check(part["recipe"]["frames"][3]["data"][4:] == list(tag), "user code")
        check((model | {"recipe":part["recipe"]}) == part, "non-transport change")
        with Path("/out", name+".toml").open("x") as stream:
            stream.write(text)


if __name__ == "__main__":
    main()
