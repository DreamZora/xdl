"""Isolate typing overhead from array structure and balanced reduction."""
from pathlib import Path

from experiments.stage92.mask.clients import edit

HERE = Path(__file__).resolve().parent


def concrete():
    source = (HERE / "generic/calibrate.xdl").read_text()
    source = edit(source, """    fn product[A: type(int), B: type(int)](x: A, k: B) -> auto {
        return mul(x, k)
    }""", """    fn product_u(x: uint[W], k: uint[G]) -> uint[P] {
        return umul(x, k)
    }
    fn product_s(x: sint[W], k: sint[G]) -> sint[P] {
        return smul(x, k)
    }""")
    source = edit(source, "return product(d.reading", "return product_u(d.reading")
    source = edit(source, "return product(as_sint", "return product_s(as_sint")
    source = edit(source, """    fn add[T: type(int)](x: T, y: T) -> T {
        return x +% y
    }""", """    fn add_u(x: uint[S], y: uint[S]) -> uint[S] {
        return x +% y
    }
    fn add_s(x: sint[S], y: sint[S]) -> sint[S] {
        return x +% y
    }""")
    source = edit(source, "sum_u[N], add", "sum_u[N], add_u")
    return edit(source, "sum_s[N], add", "sum_s[N], add_s")
