"""Check a complete same-code equivalence class at one physical destination."""
from tiles import split


def wire(target, location):
    x, y, _ = split(target)
    dx, dy, name = location
    return f"x{x+dx}y{y+dy}_{name}"


def resolves(proof, target, source, codes, observed, incoming):
    """Require a unique directed arc in every group for every matching spelling."""
    if not proof or proof["target"] != target or proof["physical"] != source:
        return False
    if sorted(incoming) != sorted(proof["incoming"]) or incoming.count(source) != 1:
        return False
    if dict(proof["code"]) != observed or proof["groups"] != {"plans":53, "fit":108, "review":72}:
        return False
    matches = {s for s, row in codes.items() if row == observed}
    all_spellings = [tuple(item["key"]) for item in proof["spellings"]]
    if len(matches) != len(all_spellings) or set(all_spellings) != matches:
        return False
    for item in proof["spellings"]:
        if item["direct"] and wire(target, item["key"]) != source:
            return False
        if item["evidence"].keys() != proof["groups"].keys():
            return False
        for records in item["evidence"].values():
            options = {wire(target, pos) for pos, count in records if count > 0}
            if [v for v in incoming if v in options] != [source]:
                return False
    return len(matches) >= 2
