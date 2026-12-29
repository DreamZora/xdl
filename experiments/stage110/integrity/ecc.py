"""Test the full extended Hamming (8,4) code against an independent codebook."""

from experiments.stage13.cases import Case

# Index by payload. Bits 2, 4, 5 and 6 of each entry carry bits 0 through 3.
WORDS = (0x00, 0x87, 0x99, 0x1E, 0xAA, 0x2D, 0x33, 0xB4,
         0x4B, 0xCC, 0xD2, 0x55, 0xE1, 0x66, 0x78, 0xFF)


def nearest(received):
    distance, data = min(((received ^ word).bit_count(), i) for i, word in enumerate(WORDS))
    return dict(data_out=data if distance <= 1 else 0,
                corrected=int(distance == 1), uncorrectable=int(distance > 1))


def cases():
    encoded = [(dict(data_in=i), dict(word=word)) for i, word in enumerate(WORDS)]
    decoded = []
    for i, word in enumerate(WORDS):
        for mask in range(256):
            received = word ^ mask
            flips = mask.bit_count()
            if flips <= 2:
                expected = dict(data_out=i if flips < 2 else 0,
                                corrected=int(flips == 1), uncorrectable=int(flips == 2))
            else:
                # Exercise miscorrections and undetected aliases as well as rejections.
                expected = nearest(received)
            decoded.append((dict(received=received), expected))

    return (Case("secded_encode", {}, dict(data_in=4), dict(word=8), encoded),
            Case("secded_decode", {}, dict(received=8),
                 dict(data_out=4, corrected=1, uncorrectable=1), decoded))
