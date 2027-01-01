"""Map tile coordinates to contiguous CRAM/BRAM bit ranges, before design input."""

from itertools import accumulate


# Columns on the north and south edges are interleaved with logic columns.
# See IceStorm format.rst and the source notes in NOTICE.
EDGE_COLUMNS = (23, 25, 26, 27, 16, 17, 18, 19, 20, 14, 32, 33, 34, 35, 36, 37, 4, 5)


def command(op, value):
    return [op, value >> 8, value & 255]


class Layout:
    def __init__(self, device, width, height, tiles, widths):
        self.xmax, self.ymax = width - 1, height - 1
        self.split = 20 if device == "5k" else self.ymax // 2
        # The two sides have mirror-image column widths. Each quadrant
        # also has two reserved columns for global configuration.
        columns = [widths[tiles[x, 1]] for x in range(width // 2)]
        self.columns = list(accumulate(columns, initial=0))
        self.stride = self.columns[-1] + 2
        self.rows = [16 * (self.split + 1), 16 * (self.ymax - self.split)] * 2
        self.ram_widths = [8 * self.split, 8 * (self.ymax - self.split - 1)] * 2

        self.bits = 0
        self.cram_starts = []
        self.bram_starts = []
        frames = [
            {"prefix": [0x7E, 0xAA, 0x99, 0x7E, 0x51, 0, 1, 5]},
            {"reset": True, "prefix": [0x92, 0, 0x20]},
        ]
        prefix = command(0x62, self.stride - 1)
        if device != "5k":
            prefix += command(0x72, self.rows[0])
        prefix += command(0x82, 0)
        for bank, rows in enumerate(self.rows):
            self.cram_starts.append(self.bits)
            if device == "5k":
                prefix += command(0x72, rows)
            prefix += [0x11, bank, 1, 1]
            frames.append(self.frame(prefix, rows * self.stride))
            prefix = []

        if device != "5k":
            prefix += command(0x62, self.ram_widths[0] - 1)
        prefix += command(0x72, 128)
        for bank, stride in enumerate(self.ram_widths):
            self.bram_starts.append(self.bits)
            prefix += [0x11, bank]
            for offset in (0, 128):
                prefix += command(0x82, offset)
                if device == "5k":
                    prefix += command(0x62, stride - 1)
                prefix += [1, 3]
                frames.append(self.frame(prefix, 128 * stride))
                prefix = []
        frames.append({"prefix": [0x22], "checksum": True, "suffix": [1, 6, 0]})
        self.recipe = dict(order="msb", crc="ccitt_false", frames=frames)

    def frame(self, prefix, size):
        start = self.bits
        self.bits += size
        return dict(prefix=prefix, source=[start, size // 8], suffix=[0, 0])

    def cram(self, bank, column, row):
        if not (0 <= column < self.stride and 0 <= row < self.rows[bank]):
            raise ValueError(f"outside CRAM bank {bank}: {column},{row}")
        return self.cram_starts[bank] + row * self.stride + column

    def address(self, x, y, row, column):
        right, upper = x > self.xmax // 2, y > self.split
        col = self.xmax - x if right else x
        line = self.ymax - y if upper else y
        if y in (0, self.ymax):
            column = EDGE_COLUMNS[column]
            # Rows 2 and 3 within each four-row group are exchanged.
            row ^= (row >> 1) & 1
        if right or (x == 0 and self.columns[1] == 18):
            u = self.columns[col + 1] - 1 - column
        else:
            u = self.columns[col] + column
        v = line * 16 + (15 - row if upper or y == 0 else row)
        return self.cram(2 * right + upper, u, v)

    def bram(self, x, y, addr, bit):
        upper = y > self.split
        bank = 2 * (x > self.xmax // 2) + upper
        block = (y - 1 - (self.split if upper else 0)) // 2
        return self.bram_starts[bank] + self.ram_widths[bank] * addr + 16 * block + 15 - bit
