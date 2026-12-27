"""Small integer grammar for static template controls. No Python evaluation."""
import ast
import operator
import re

MAX_VALUE = (1 << 31) - 1
NAME = r"[A-Za-z_][A-Za-z_0-9]{0,62}"
ARITH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}
COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
           ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}


def number(value):
    if type(value) is not int or not 0 <= value <= MAX_VALUE:
        raise ValueError(f"E_STATIC: expected integer in 0..{MAX_VALUE}, got {value!r}")
    return value


def decimal(text):
    if not re.fullmatch(r"[0-9]{1,10}", text):
        raise ValueError(f"E_PARAM: expected a decimal integer, got {text!r}")
    return number(int(text))


def expression(text, names, axes, condition=False):
    """Validate every branch, including references in conditionally absent rows."""
    text = text.strip()
    if not 1 <= len(text) <= 256 or not re.fullmatch(r"[a-zA-Z_0-9 ()+*!=<>\[\]\t-]+", text):
        raise ValueError(f"E_EXPR: invalid expression {text!r}")
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError as exc:
        raise ValueError(f"E_EXPR: invalid expression {text!r}") from exc

    def integer(expr, depth=0):
        if depth > 32:
            raise ValueError("E_QUOTA: static expression too deep")
        if isinstance(expr, ast.Constant):
            number(expr.value)
        elif isinstance(expr, ast.Name):
            if expr.id not in names:
                raise ValueError(f"E_STATIC: unknown parameter or coordinate {expr.id!r}")
        elif isinstance(expr, ast.BinOp) and type(expr.op) in ARITH:
            integer(expr.left, depth+1)
            integer(expr.right, depth+1)
        elif isinstance(expr, ast.Subscript):
            shift = expr.slice
            if not (isinstance(expr.value, ast.Name) and expr.value.id in axes
                    and isinstance(shift, ast.UnaryOp) and type(shift.op) in (ast.USub, ast.UAdd)
                    and isinstance(shift.operand, ast.Constant) and number(shift.operand.value) > 0):
                raise ValueError("E_INDEX: expected loop coordinate with signed offset, e.g. r[-1]")
        else:
            raise ValueError(f"E_EXPR: invalid integer expression {text!r}")

    if condition:
        if not (isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE):
            raise ValueError("E_EXPR: expected a single integer comparison")
        integer(node.left)
        integer(node.comparators[0])
    else:
        integer(node)
    return node


def value(node, scope, bounds):
    def read(expr):
        if isinstance(expr, ast.Name):
            return scope[expr.id]
        if isinstance(expr, ast.Constant):
            return expr.value
        if isinstance(expr, ast.Subscript):
            name, shift = expr.value.id, expr.slice
            sign = -1 if isinstance(shift.op, ast.USub) else 1
            index = scope[name] + sign*shift.operand.value
            if not 0 <= index < bounds[name]:
                raise ValueError(f"E_INDEX: {name} neighbor {index} outside 0..{bounds[name]-1}")
            return index
        if isinstance(expr, ast.Compare):
            return COMPARE[type(expr.ops[0])](read(expr.left), read(expr.comparators[0]))
        return number(ARITH[type(expr.op)](read(expr.left), read(expr.right)))

    return read(node)
