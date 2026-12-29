"""Post-response mutations. These are independent of either author's self-tests."""

# Same intended fault, expressed at the nearest accessible point in each answer.
EDITS = {
    "ties_up": {
        "manual": [("rem > 4", "rem >= 4")],
        "usinglib": [("replacement = scale.rounded",
                      "replacement = slice(raw, 3, 0) == 4 ? scale.rounded +% 1 : scale.rounded")],
    },
    "ignore_sign": {
        "manual": [("cat(bit_at(raw, 9), slice(raw, 9, 3))",
                    "cat(bit_at(raw, 9) ^ bit_at(raw, 9), slice(raw, 9, 3) & 63)")],
        "usinglib": [("data_in = raw", "data_in = raw & 511")],
    },
    "ignore_mask": {
        "manual": [("& mask", "& 255")],
        "usinglib": [("mask = mask", "mask = 255")],
    },
    "invert_changed": {
        "manual": [("merged != old", "merged == old")],
        "usinglib": [("patch.changed", "!patch.changed")],
    },
    "invert_inexact": {
        "manual": [("rem != 0", "rem == 0")],
        "usinglib": [("scale.inexact", "!scale.inexact")],
    },
    "two_stages": {
        "manual": [("advance ? stage2 : stage3", "advance ? stage1 : stage3")],
        "usinglib": [("N = 3", "N = 2")],
    },
    "advance_on_stall": {
        "manual": [("advance ?", "(advance | !advance) ?")],
        "usinglib": [("advance = advance", "advance = advance | !advance")],
    },
    "accept_bubble": {
        "manual": [("cat(accept_data,", "cat(accept_data | !accept_data,"),
                    ("accept_data ? token", "(accept_data | !accept_data) ? token")],
        "usinglib": [("valid_in = accept_data", "valid_in = accept_data | !accept_data")],
    },
}


def mutate(text, role, fault):
    for old, new in EDITS[fault][role]:
        count = 3 if role == "manual" and old == "advance ?" else 1
        if text.count(old) != count:
            raise ValueError((role, fault, old))
        text = text.replace(old, new)
    return text


def predictions(rows, fault=None):
    """Integer division and a shift history, separate from the frozen queue oracle."""
    empty = dict(valid=0, word=0, changed=0, inexact=0)
    depth = 2 if fault == "two_stages" else 3
    history = [empty] * depth
    for sample, row in enumerate(rows, 1):
        pins = row["inputs"]
        before = history[-1] if sample > 1 else None
        if pins["rst"]:
            history = [empty] * depth
        elif pins["advance"] or fault == "advance_on_stall":
            raw = pins["raw"]
            signed = raw - ((raw >> 9) << 10)
            quotient, remainder = divmod(raw & 511 if fault == "ignore_sign" else signed, 8)
            up = remainder > 4 or (remainder == 4 and (fault == "ties_up" or quotient % 2))
            mask = 255 if fault == "ignore_mask" else pins["mask"]
            word = (pins["old"] & (mask ^ 255)) | ((quotient + int(up)) & mask)
            token = dict(valid=1, word=word,
                         changed=int((word != pins["old"]) ^ (fault == "invert_changed")),
                         inexact=int((remainder != 0) ^ (fault == "invert_inexact")))
            take = pins["accept_data"] or fault == "accept_bubble"
            history = [token if take else empty] + history[:-1]
        yield dict(sample=sample, before=before, after=history[-1])


def first_fault(rows, fault):
    for row, actual in zip(rows, predictions(rows, fault), strict=True):
        if row["expect"] != actual["after"]:
            return dict(sample=actual["sample"], expected=row["expect"], actual=actual["after"])
    raise ValueError(f"undetected fault {fault}")
