"""Check two candidate bit-vector operations against independent integer results."""

import ctypes
from pathlib import Path
import subprocess
import tempfile


# Keep the C ABI at 32 bits. The simulated operands themselves are eight bits.
IR = """
define i32 @wide_add(i32 %a, i32 %b) {
  %x = trunc i32 %a to i8
  %y = trunc i32 %b to i8
  %lhs = zext i8 %x to i9
  %rhs = zext i8 %y to i9
  %sum = add i9 %lhs, %rhs
  %out = zext i9 %sum to i32
  ret i32 %out
}

define i32 @logical_right(i32 %a, i32 %b) {
  %x = trunc i32 %a to i8
  %amount = trunc i32 %b to i8
  %in_range = icmp ult i8 %amount, 8
  %safe = select i1 %in_range, i8 %amount, i8 0
  %shifted = lshr i8 %x, %safe
  %value = select i1 %in_range, i8 %shifted, i8 0
  %out = zext i8 %value to i32
  ret i32 %out
}
"""


def check(build_dir, level, target):
    library = build_dir / f"bits{level}.so"
    subprocess.run(
        ["clang", level, "-shared", "-fPIC", "-x", "ir", "-", "-o", str(library)],
        input=f'target triple = "{target}"\n{IR}',
        text=True,
        check=True,
    )
    model = ctypes.CDLL(str(library))
    for operation, reference in (
        (model.wide_add, lambda a, b: a + b),
        (model.logical_right, lambda a, b: a >> b),
    ):
        operation.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        operation.restype = ctypes.c_uint32
        count = 0
        for a in range(256):
            for b in range(256):
                actual = operation(a, b)
                expected = reference(a, b)
                if actual != expected:
                    raise ValueError(
                        f"{level} {operation.__name__}({a}, {b}) "
                        f"expected {expected}, got {actual}"
                    )
                count += 1
        print(f"{level} {operation.__name__}: {count} pairs passed")


if __name__ == "__main__":
    triple = subprocess.check_output(["clang", "-print-target-triple"], text=True).strip()
    with tempfile.TemporaryDirectory() as directory:
        for optimization in ("-O0", "-O2"):
            check(Path(directory), optimization, triple)
