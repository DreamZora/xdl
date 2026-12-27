"""Prototype C. Full project key at each external call, no file-local binding."""
import re


def prefix(key):
    return key.replace(".", "::") + "::"


def parse(line):
    match = re.search(r"\binst\s+\w+\s*=\s*(\w+(?:::\w+)*)::\w+", line)
    return match[1].replace("::", ".") if match else None
