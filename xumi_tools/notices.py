"""Read successful V1 parameter notices without changing failure diagnostics."""


def parameter_notices(reply):
    if "notices" not in reply:
        return ()
    items = reply["notices"]
    if not isinstance(items, list) or not items:
        raise ValueError("expected a nonempty compiler notices array")
    for item in items:
        if (not isinstance(item, dict) or item.get("code") != "N_UNVERIFIED_PARAMS"
                or not all(isinstance(item.get(k), str) and item[k]
                           for k in ("message", "source", "instance", "module"))
                or not isinstance(item.get("parameters"), dict)
                or not all(type(value) is int for value in item["parameters"].values())):
            raise ValueError("invalid compiler parameter notice")
        at = item.get("at")
        if (not isinstance(at, dict)
                or not all(type(at.get(k)) is int and at[k] > 0
                           for k in ("line", "column", "end_column"))
                or at["end_column"] < at["column"]):
            raise ValueError("invalid compiler notice location")
    return items
