"""Hand-sized checks independent of both the frame encoder and physical mapping."""
from pathlib import Path
from struct import pack, unpack
from tempfile import TemporaryDirectory

from .readback import bits, inspect
from .transport import check


def tagged_crc(assignments, width):
    state = 0
    for tag, value in assignments:
        for i in range(32 + width):
            incoming = (value if i < 32 else tag) >> (i if i < 32 else i - 32)
            carry = (state ^ incoming) & 1
            state >>= 1
            if carry:
                state ^= 0x82f63b78
    return state


def column(data, address, mark):
    header = bytes([mark, 0, 0, address])
    plane = 1
    for i in reversed(range(32)):
        for word in unpack("<II", data):
            mix = ((word >> i) ^ (plane >> 31)) & 1
            plane = ((plane << 1) & 0xffffffff) ^ (0xf4acfb13 if mix else 0)
    body = header + data + pack("<IH", 0 if address == 4 else plane, 0)
    return body + modbus(body)


def modbus(body):
    state = 0xffff
    for byte in body:
        for i in range(8):
            state = (state >> 1) ^ (0xa001 if (state ^ (byte >> i)) & 1 else 0)
    return pack("<H", state)


def exercise(binary, deliver, original):
    template = (original.parent/"device.toml").read_text()
    source = (original/"demo.xum").read_text()
    pins = (original/"pins.json").read_text()
    header, rest = template.split("[recipe]")
    header = header.replace("bits = 8", "bits = 191").replace("ones = [0]", "ones = [0, 63, 190]")
    end = rest[rest.index("[modes.read]"):]
    common = """
[recipe]
order = "msb"
crc = "ccitt_false"
[[recipe.frames]]
[recipe.frames.bank]
frame_bytes = 8
word_bytes = 4
endian = "little"
padding = 0
records = [{region=0,address=3,source=0,repeat={count=2}},
           {region=0,address=9,source=127}]
"""
    checks = """
fields = [{field="address",bytes=1,endian="big"}]
[recipe.frames.bank.record_checks]
prefix_bytes = 3
first = [65]
last = [90]
gap_bytes = 2
crc16_modbus = true
plane_crc32 = {polynomial=0xf4acfb13, initial=1, zero_ranges=[[4,4]]}
"""
    burst = """
[recipe.frames.bank.tagged_words]
tag_shift = 4
tag_bits = 3
setup = [{command=0x31, value=0x41627394}]
port = 0x47
idle = [0x1234]
count_prefix = 0x80000000
count_bits = 12
crc32c_header = 0x01
"""
    # The last record starts one bit before a word boundary. Its leading
    # zero is also the preceding record's final bit.
    chunks = (bytes.fromhex("6e00000000000001"), bytes(8), bytes(7)+b"\x01")
    nested = b"".join(column(d, a, m) for d, a, m in zip(chunks, [3,4,9], [65,0,90], strict=True))
    payload = b"".join(chunks)
    crc = tagged_crc([(3, 0x41627394)] + [(4, v) for v in unpack("<6I", payload)], 3)
    tagged = pack("<5I", 0x31, 0x41627394, 0x1234, 0x47, 0x80000006) + payload + pack("<II", 1, crc)
    results = {}
    for name, extra, expected, faults in (("column", checks, nested, (0,3,12,19,32,40,59)),
                                          ("tagged", burst, tagged, (0,4,8,12,16,20,44,51))):
        spec = header + common + extra + end
        image = deliver(name, source="demo.xum", design=source, device=spec, pins=pins)
        check(image == expected, (name, image.hex(), expected.hex()))
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"device.toml"
            path.write_text(spec)
            for index in faults:
                altered = bytearray(image)
                altered[index] ^= 1
                inspect(binary, path, altered, reject=True)
            points = {0: (False,True), 63: (True,True), 127: (False,True), 190: (True,True)}
            observed = bits(binary, path, image, points)
        results[name] = dict(actual=image.hex(), rejected=faults, recovered=observed)
    for bad, message in [
        (checks.replace("[4,4]", "[4,5],[5,6]"), "zero_ranges"),
        (checks.replace("prefix_bytes = 3", "prefix_bytes = 0"), "prefix"),
        (burst.replace("tag_bits = 3", "tag_bits = 30"), "tag must fit"),
        (burst.replace("tag_bits", "tag_bit"), "tag_bit"),
        (burst.replace("count_bits = 12", "count_bits = 2"), "do not fit"),
    ]:
        deliver("word-retry", source="demo.xum", design=source, device=header+common+bad+end,
                pins=pins, error=message)
    check(deliver("word-retry", source="demo.xum", design=source, device=header+common+burst+end,
                  pins=pins) == tagged, "word recovery")
    return results
