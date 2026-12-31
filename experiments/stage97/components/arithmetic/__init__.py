"""Pointwise replacements for the three public examples."""
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
LIB = HERE.parent / 'lib'
LEGACY = Path('experiments/stdlib')
INITIAL = LIB.relative_to(ROOT)
CALL = re.compile(r"^    inst (\w+) = (\w+)\.(\w+)\[.*$", re.M)

# Local versions: the key is the call being *removed*. Each exposes the same
# outputs as its trial module. Multiplication and shifting use current Xumi.
INLINE = {
    "unsigned_product": "let stride_unit_product = umul(row, stride)",
    "add_carry": """let pre = base +& delta
    let total = extra ? pre +% 1 : pre
    let add_sum = slice(total, W - 1, 0)
    let add_carry_out = bit_at(total, W)
    let add_overflow = (bit_at(base, W - 1) == bit_at(delta, W - 1)) & (bit_at(base, W - 1) != bit_at(add_sum, W - 1))
    let add_unsigned_sat = add_carry_out ? (base & 0) -% 1 : add_sum
    let add_limit = shl((base & 0) +% 1, W - 1)
    let add_signed_sat = add_overflow ? (bit_at(base, W - 1) ? add_limit : add_limit -% 1) : add_sum""",
    "sub_borrow": """let partial = base -% delta
    let sub_difference = extra ? partial -% 1 : partial
    let sub_borrow_out = (base < delta) | ((base == delta) & extra)
    let sub_overflow = (bit_at(base, W - 1) != bit_at(delta, W - 1)) & (bit_at(base, W - 1) != bit_at(sub_difference, W - 1))
    let sub_unsigned_sat = sub_borrow_out ? 0 : sub_difference
    let sub_limit = shl((base & 0) +% 1, W - 1)
    let sub_signed_sat = sub_overflow ? (bit_at(base, W - 1) ? sub_limit : sub_limit -% 1) : sub_difference""",
    "signed_order": """let sign_mask = shl((a & 0) +% 1, A - 1)
    let sort_less = (a ^ sign_mask) < (b ^ sign_mask)
    let sort_minimum = sort_less ? a : b
    let sort_maximum = sort_less ? b : a""",
    "magnitude": """let measure_negative = bit_at(sample, A - 1)
    let measure_magnitude = measure_negative ? (sample & 0) -% sample : sample""",
    "signed_product": "let gain_product = smul(sample, coeff)",
    "shift_by": """let scale_left = shl(raw, N)
    let scale_right = sar(raw, N)""",
    "shift": """let short_left = shl(value, amount)
    let short_right = signed_mode ? sar(value, amount) : shr(value, amount)""",
    "wide_shift": """let complete_left = shl(value, distance)
    let complete_right = signed_mode ? sar(value, distance) : shr(value, distance)""",
    "rotate": """let turn_valid = distance <= W - 1
    let twice = cat(value, value)
    let turn_left = turn_valid ? slice(shl(twice, distance), 2 * W - 1, W) : value
    let turn_right = turn_valid ? slice(shr(twice, distance), W - 1, 0) : value""",
    "window": """let field_valid = distance <= W - N
    let data = slice(shr(value, distance), N - 1, 0)
    let diff = slice(cat(value & 0, data ^ patch), W - 1, 0)
    let field_extracted = field_valid ? data : 0
    let field_updated = field_valid ? value ^ shl(diff, distance) : value""",
}

FAULT = {
    "unsigned_product": ("b = stride", "b = stride & 1"),
    "add_carry": ("carry_in = extra", "carry_in = 0"),
    "sub_borrow": ("borrow_in = extra", "borrow_in = !extra"),
    "signed_order": ("a = a, b = b", "a = b, b = a"),
    "magnitude": ("data_in = sample", "data_in = sort.maximum"),
    "signed_product": ("product.signed_product", "product.unsigned_product"),
    "shift_by": ("arithmetic = 1", "arithmetic = 0"),
    "shift": ("arithmetic = signed_mode)", "arithmetic = !signed_mode)"),
    "wide_shift": ("amount = distance, arithmetic", "amount = distance & 1, arithmetic"),
    "rotate": ("to_left = turn.left", "to_left = turn.right"),
    "window": ("offset = distance", "offset = distance & 1"),
}


def source(top, keep):
    text = (HERE / f"{top}.xum").read_text()
    for call in list(CALL.finditer(text)):
        instance, library, unit = call.groups()
        if unit not in keep:
            text = text.replace(call.group(), "    " + INLINE[unit])
            text = text.replace(instance + ".", instance + "_")
    for key in re.findall(r"^import trial\.(\w+)", text, re.M):
        if f" = {key}." not in text:
            text = text.replace(f"import trial.{key}\n", "")
    return text.lstrip()


def inject(text, name):
    old, new = FAULT[name]
    if name == "shift":
        # The full-width instance also has an arithmetic control.
        old, new = "amount = amount, " + old, "amount = amount, " + new
    if text.count(old) != 1:
        raise ValueError((old, text))
    return text.replace(old, new)


def binding(top, keep, label):
    text = source(top, keep)
    if not keep:
        return text, [], []
    if label == "legacy":
        text = text.replace("import trial.", "import std.")
        names = []
        for name in keep:
            old = "X" + "".join(part.capitalize() for part in name.split("_"))
            text = text.replace(f".{name}[", f".{old}[")
            names.append(old)
        return text, ["--library-root", LEGACY], [f"{LEGACY}/std/{n}.xum" for n in names]
    root = INITIAL if label == "initial" else LIB
    return text, ["--library-root", root], [f"{root}/trial/{n}.xum" for n in keep]
