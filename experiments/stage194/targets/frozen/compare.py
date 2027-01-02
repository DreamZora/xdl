"""Locate differences in new physical outputs; never consult a prior run."""
import json

# Native errors are checked by the archived runner, including rejection and
# absence of output. A diagnostic can gain detail without changing hardware.
EXPECTED = {
    "xc7-stepdown": (16, 14, {"unknown": "E_DEVICE_DATA"}),
    "xc7-feedback": (19, 14, {name: "E_IMPLEMENT" for name in
                               ("no-clock", "no-feedback", "wrong-output")}),
    "cv-gpio": (12, 8, {"wrong-part": "E_DEVICE_DATA", "wrong-package": "E_DEVICE_DATA",
                         "cut": "E_IMPLEMENT"}),
}
ROLES = ("frozen", "development")


def delta(a, b, path):
    if type(a) is type(b) and a == b:
        return None
    if isinstance(a, dict) and isinstance(b, dict):
        for key in dict.fromkeys([*a, *b]):
            if key not in a or key not in b:
                return dict(path=path+"/"+key, absent=ROLES[int(key in a)])
            diff = delta(a[key], b[key], path+"/"+key)
            if diff:
                return diff
    if isinstance(a, list) and isinstance(b, list):
        for i, (x, y) in enumerate(zip(a, b)):
            diff = delta(x, y, f"{path}/{i}")
            if diff:
                return diff
        return delta(len(a), len(b), path+"/length")
    if isinstance(a, (bytes, str)) and type(a) is type(b):
        index = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        return dict(path=path, **({"byte": index} if isinstance(a, bytes) else {"character": index}),
                    frozen=repr(a[index:index+36]), development=repr(b[index:index+36]))
    return dict(path=path, frozen=a, development=b)


def describe(base, role, project, revision, checker):
    path = base / "report.json"
    if not path.exists():
        return dict(status="not_run", revision=revision)
    data = json.loads(path.read_bytes())
    if (data["revision"], data["checker_revision"], data["input_revision"]) != (revision, checker, checker):
        raise ValueError(f"{project} {role}: inconsistent program or checker identity")
    if data["status"] != "pass":
        return data
    cases, faults, errors = EXPECTED[project]
    diagnostics = {}
    for name, code in errors.items():
        process = json.loads((base/name/"process.json").read_bytes())
        text = process["stderr"].strip()
        if process["exit"] != 1 or not text.startswith(code+":") or (base/name/"work/out").exists():
            raise ValueError(f"{project} {role}: expected {code} without output for {name}")
        diagnostics[name] = text
    deliveries = data["deliveries"]
    names = [row["name"] for row in deliveries] if isinstance(deliveries, list) else list(deliveries)
    files = sorted(p.parents[2].name for p in base.glob("*/work/out/image.bit"))
    if (len(names), len(data["rejections"]), sorted(names)) != (cases, faults, files):
        raise ValueError(f"{project} {role}: incomplete deliveries or faults")
    return dict(status="pass", revision=revision, device_revision=data["compile"]["revision"],
                deliveries=deliveries, faults=data["rejections"], diagnostics=diagnostics,
                restored=data["restored"], timing=data["timing"], board=data["board"])


def compare(root, project, info, checker):
    result = {"status": "failed"}
    paths = [root / role / project for role in ROLES]
    for role, folder in zip(ROLES, paths):
        result[role] = describe(folder, role, project, info[role]["revision"], checker)
    frozen, current = (result[role] for role in ROLES)
    if frozen["status"] != "pass" or current["status"] != "pass":
        result["first_failure"] = delta(frozen.get("failure", frozen["status"]),
                                         current.get("failure", current["status"]), project)
        return result

    differences = result["first_differences"] = {}
    for key in ("deliveries", "faults", "diagnostics"):
        differences[key] = delta(frozen[key], current[key], key)
    diffs = ("circuit.json", "layout.json", "image.bit")
    for filename in diffs:
        differences[filename] = None
    labels = frozen["deliveries"]
    if isinstance(labels, list):
        labels = [entry["name"] for entry in labels]
    for label in labels:
        for filename in diffs:
            if differences[filename] is not None:
                continue
            left, right = (p/label/"work/out"/filename for p in paths)
            if not right.is_file():
                differences[filename] = dict(path=label+"/"+filename, absent="development")
                continue
            a, b = left.read_bytes(), right.read_bytes()
            differences[filename] = delta(a, b, label+"/"+filename)
    # Diagnostics are reported verbatim in both arms. Expected rejection,
    # error code and failure to create output are independently mandatory.
    if all(value is None for key, value in differences.items() if key != "diagnostics"):
        result["status"] = "pass"
    return result
