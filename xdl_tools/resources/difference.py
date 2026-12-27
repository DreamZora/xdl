"""Pair source objects by path, never by node number or synthesized cell name."""

from .inventory import FORMAT, digest


def checked(saved):
    if not isinstance(saved, dict) or saved.get("format") != FORMAT:
        raise ValueError("unsupported resource report")
    body = {key: value for key, value in saved.items() if key != "report_sha256"}
    if digest(body) != saved.get("report_sha256"):
        raise ValueError("resource report digest mismatch")
    return saved


def changed(old, new):
    return sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))


def compare(before, after):
    if before["top"] != after["top"]:
        raise ValueError("cannot compare different top modules")
    if before["compiler"] != after["compiler"] or before["yosys"] != after["yosys"]:
        raise ValueError("cannot compare different toolchains")
    if before["generic"].keys() != after["generic"].keys():
        raise ValueError("cannot compare different synthesis targets")
    for target, left in before["generic"].items():
        right = after["generic"][target]
        if any(left.get(k) != right.get(k) for k in ("command", "inspect_command")):
            raise ValueError(f"{target}: cannot compare different synthesis commands")
    inputs = {k: changed(before["inputs"][k], after["inputs"][k])
              for k in ("sources", "images", "params", "image_files")}
    if any("libraries" in r["inputs"] for r in (before, after)):
        inputs["libraries"] = changed(*(r["inputs"].get("libraries", {}) for r in (before, after)))
    timing = [{t["file"]: t["sha256"] for t in r["inputs"]["timing"]} for r in (before, after)]
    inputs["timing"] = changed(*timing)
    inputs["project_changed"] = before["inputs"].get("project_key") != after["inputs"].get("project_key")
    inputs["effective_params"] = changed(before["parameters"], after["parameters"])
    edits, moved, direct, affected = {}, [], set(), set()

    def objects(report, path):
        if path not in report["paths"]:
            return {}
        definition = report["definitions"][report["paths"][path]]
        return {name: dict(info, source=definition["source"])
                for name, info in definition["items"].items()}

    def properties(item):
        return {k: v for k, v in item.items() if k not in {"source", "at", "read_at", "write_at"}}

    for path in sorted(before["paths"].keys() | after["paths"].keys()):
        old, new = objects(before, path), objects(after, path)
        for name in changed(old, new):
            full = f"{path}.{name}"
            if name in old and name in new and properties(old[name]) == properties(new[name]):
                moved.append(full)
            else:
                edits[full] = dict(before=old.get(name), after=new.get(name))
        if path not in after["paths"]:
            continue
        key = after["paths"][path]
        unit = after["definitions"][key]
        if (before["paths"].get(path) != key or unit["source"] in inputs["sources"]
                or (path == after["top"] and inputs["params"])
                or any(i.get("image") in inputs["images"] for i in unit["items"].values())):
            direct.add(path)
            parent = path
            while parent:
                affected.add(parent)
                parent = parent.rpartition(".")[0]

    generic = {}
    for target, current in after["generic"].items():
        prior = before["generic"][target]
        if prior["command"] != current["command"]:
            raise ValueError(f"changed synthesis recipe: {target}")
        generic[target] = {
            stage: {k: v - prior[stage][k] for k, v in current[stage].items() if type(v) is int}
            for stage in ("raw", "mapped")}
    return dict(baseline=before["report_sha256"], inputs=inputs,
                outputs=changed(before["outputs"], after["outputs"]),
                paths=changed(before["paths"], after["paths"]),
                direct_paths=sorted(direct), affected_paths=sorted(affected),
                edits=edits, moved=moved,
                estimate={k: v - before["estimate"][k] for k, v in after["estimate"].items()},
                generic=generic)
