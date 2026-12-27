"""Prototype B. Explicit local binding for every key, even when names match."""
import re


def header(key, alias):
    return f'const {alias} = @import("{key}")'


def parse(line):
    match = re.fullmatch(r'const (\w+) = @import\("(\w+(?:\.\w+)*)"\)', line)
    return (match[2], match[1]) if match else None
