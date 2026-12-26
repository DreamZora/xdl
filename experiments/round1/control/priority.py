"""Two small lowering experiments for independent single-bit state fields."""
import re


def identifier(name):
    if not isinstance(name, str) or not re.fullmatch("[a-zA-Z_][a-zA-Z_0-9]*", name):
        raise ValueError(f"expected a simple signal name, got {name!r}")
    return name


def sticky_bit(name, *, set_when, clear_when, wins):
    """Library approach. The caller must choose the collision policy."""
    name, up, down = map(identifier, (name, set_when, clear_when))
    if wins == "set":
        expr = f"{up} | ({name} & !{down})"
    elif wins == "clear":
        expr = f"({up} | {name}) & !{down}"
    else:
        raise ValueError("select set or clear on collision")
    return f"next {name} = {expr}"


def ordered_bit(name, *updates):
    """Candidate. First enabled assignment wins. Otherwise retain old state."""
    expr = identifier(name)
    seen = set()
    if not updates:
        raise ValueError(f"{name}: missing updates")
    for cond, value in reversed(updates):
        identifier(cond)
        if cond in seen:
            raise ValueError(f"{name}: repeated guard {cond}")
        seen.add(cond)
        if type(value) is not int or value not in (0, 1):
            raise ValueError(f"{name}: expected a bit, got {value!r}")
        expr = f"({cond} ? {value} : {expr})"
    return f"next {name} = {expr[1:-1]}"


FIELDS = (("success", "succeeded"), ("error_seen", "rejected"))


def render(source, candidate=False, reverse_success=False):
    """Change just the two sticky status equations. Keep all line positions."""
    for name, event in FIELDS:
        reverse = reverse_success and name == "success"
        if candidate:
            updates = [(event, 1), ("dismiss", 0)]
            if reverse:
                updates.reverse()
            line = ordered_bit(name, *updates)
        else:
            line = sticky_bit(name, set_when=event, clear_when="dismiss",
                              wins="clear" if reverse else "set")
        source, count = re.subn(f"(?m)^        next {name} = .+$", "        " + line, source)
        if count != 1:
            raise ValueError(f"expected one driver of {name}, got {count}")
    return source
