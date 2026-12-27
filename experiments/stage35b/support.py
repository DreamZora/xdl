"""Determine required timing pairs from the interval specification, before mapping."""


def pairs(width, radix, fused):
    for bit in range(width):
        yield f"req[{bit}]", f"entry[{bit}]"
        yield f"picked[{bit}]", f"selected[{bit}]"
    yield "any_r[0]", "valid"
    yield "many_r[0]", "multiple"

    # Each sliding window is the union of consecutive smaller windows.
    sizes = list(map(int, radix.split("x")))
    span = 1
    level = 0
    while span < width:
        size = sizes[min(level, len(sizes)-1)]
        launch = [f"p{level}_{i}[0]" if level else f"entry[{i}]" for i in range(width)]
        last = fused and span*size >= width
        for bit, start in enumerate(launch):
            if last:
                yield start, f"picked[{bit}]"
            for i in range(bit, min(bit + span*size, width), span):
                if not last:
                    yield start, f"p{level+1}_{i}[0]"
                elif i+1 < width:
                    yield start, f"picked[{i+1}]"
                else:
                    yield start, "any_r[0]"

        # Non-overlapping groups tessellate the word starting from its MSB.
        hi = width
        while hi:
            lo = max(0, hi - span*size)
            dst = "many_r[0]" if last else f"m{level+1}_{hi-1}[0]"
            ends = list(range(hi-1, lo-1, -span))
            for end in ends:
                if len(ends) > 1:
                    yield launch[end], dst
                if span > 1 and end > lo:
                    yield f"m{level}_{end}[0]", dst
            hi = lo
        if last:
            return
        span *= size
        level += 1

    for bit in range(width):
        start = f"p{level}_{bit}[0]"
        yield start, f"picked[{bit}]"
        if bit+1 < width:
            yield start, f"picked[{bit+1}]"
    yield f"p{level}_{width-1}[0]", "any_r[0]"
    yield f"m{level}_{width-1}[0]", "many_r[0]"
