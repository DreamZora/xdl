"""Validate each author's shared, language-neutral specification before dispatch."""
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import json
from pathlib import Path
import random
import re
import shutil

from .hardware import FILES, evaluate, read_file, tools


LABEL = r"[a-z][a-z0-9_]*"
MARK = re.compile(rf"\s*//\s*(BEGIN|END)\s+({LABEL})\s*")
STAGES = ("start", "solution", "mutant")


def regions(source):
    blocks = {}
    fixed = bytearray()
    current = None
    for line in source.splitlines(keepends=True):
        mark = MARK.fullmatch(line.decode())
        if mark:
            action, name = mark.groups()
            if action == "BEGIN" and current is None and name not in blocks:
                current = name
                blocks[name] = bytearray()
            elif action == "END" and current == name:
                current = None
            else:
                raise ValueError(f"unexpected region marker {mark.group().strip()}")
        (blocks[current] if current and not mark else fixed).extend(line)
    if not blocks or current:
        raise ValueError("expected one or more paired // BEGIN name and // END name lines")
    return fixed, blocks


def changes(before, after):
    fixed, old = regions(before)
    hunks = sum(1 for _ in SequenceMatcher(None, before.splitlines(keepends=True),
                                            after.splitlines(keepends=True), autojunk=False)
                .get_grouped_opcodes(n=0))
    try:
        new_fixed, new = regions(after)
    except ValueError:
        return dict(scope=False, changed=[], hunks=hunks)
    return dict(scope=fixed == new_fixed and list(old) == list(new),
                changed=[k for k, v in old.items() if v != new.get(k)], hunks=hunks)


def manifest(folder):
    def uint(n):
        return type(n) is int and 0 <= n <= 2**31 - 1

    data = json.loads(read_file(folder / "case.json"))
    cases = data["cases"]
    if set(data) != {"kind", "cases"} or data["kind"] not in ("add", "fix", "refactor"):
        raise ValueError(f"{folder}: expected kind (add, fix, refactor) and cases")
    if len(cases) < 3 or cases[0]["tb"] != "public.sv":
        raise ValueError(f"{folder}: expected public.sv first and at least two hidden tests")
    if len({c["tb"] for c in cases}) != len(cases):
        raise ValueError(f"{folder}: duplicate tb")
    for i, case in enumerate(cases):
        if set(case) - {"tb", "params", "state", "comb_max", "depth_max"}:
            raise ValueError(f"{folder}: unknown field in {case}")
        name = case["tb"]
        if i and not re.fullmatch(r"hidden_[a-z0-9_]+\.sv", name):
            raise ValueError(f"{folder}: invalid hidden test {name}")
        if not read_file(folder / name).strip():
            raise ValueError(f"{folder}: empty test {name}")
        params = case["params"]
        if not isinstance(params, dict) or list(params) != list(cases[0]["params"]):
            raise ValueError(f"{folder}: inconsistent parameter order in {case}")
        for k, v in params.items():
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", k) or not (uint(v) or type(v) is bool):
                raise ValueError(f"{folder}: invalid parameter: {k} = {v}")
        low, high = case["state"]
        if low > high or not all(uint(x) for x in (low, high, case.get("comb_max", 0),
                                                   case.get("depth_max", 0))):
            raise ValueError(f"{folder}: invalid budget {case}")
    if not (folder / "task.md").read_text().strip():
        raise ValueError(f"{folder}: empty task")
    return data


def check_answer(paths, folder, data, lang, stage):
    file = FILES[lang]
    source = read_file(folder / stage / file)
    edits = changes(read_file(folder / "start" / file), source)
    prefix = f"{folder}/{stage}/{file}"
    if not edits["scope"] or (stage != "start" and not edits["changed"]):
        raise ValueError(f"{prefix}: invalid edit {edits}")
    result = evaluate(paths, lang, source, folder, data["cases"])
    if not result["compiled"]:
        raise ValueError(f"{prefix}: could not compile: {result.get('error', result.get('cases'))}")
    public, *hidden = result["cases"]
    if stage == "solution" and not result["ok"]:
        raise ValueError(f"{prefix}: expected a valid reference {result['cases']}")
    if stage == "start":
        if data["kind"] == "refactor":
            if public["budget"] or any(not (c["dut.sv"] and c["net.v"]) for c in result["cases"]):
                raise ValueError(f"{prefix}: refactor must preserve behavior and fail public budget")
        elif public["dut.sv"] or public["net.v"]:
            raise ValueError(f"{prefix}: expected a public RTL and netlist mismatch")
    if stage == "mutant" and not any(not c["dut.sv"] and not c["net.v"] for c in hidden):
        raise ValueError(f"{prefix}: expected a hidden RTL and netlist mismatch")
    for c in result["cases"]:
        if "error" in c and not c["dut.sv"] and "FATAL:" not in c["error"]:
            raise ValueError(f"{prefix}: test did not report a functional mismatch: {c['error']}")
    return dict(result, **edits)


def validate(paths, folders, workers):
    tasks = {name: manifest(folder) for name, folder in folders.items()}
    with ThreadPoolExecutor(workers) as pool:
        pending = {key: {stage: {lang: pool.submit(check_answer, paths, folder, tasks[key],
                                                    lang, stage) for lang in FILES}
                         for stage in STAGES} for key, folder in folders.items()}
        for key, stages in pending.items():
            data = tasks[key]
            data["preflight"] = {stage: {lang: result.result() for lang, result in answers.items()}
                                 for stage, answers in stages.items()}
            for i, test in enumerate(data["cases"]):
                ports = data["preflight"]["solution"]["xumi"]["cases"][i]["ports"]
                for stage in STAGES:
                    for lang in FILES:
                        got = data["preflight"][stage][lang]["cases"][i]["ports"]
                        if got != ports:
                            raise ValueError(f"{key}/{stage}/{lang}/{test['tb']}: {ports} != {got}")
                test["ports"] = ports
            print(f"{key}: 4 languages, 3 snapshots, {len(data['cases'])} tests each", flush=True)
    return tasks


def schedule(tasks, rounds=3):
    rng = random.Random(172)
    names, languages = sorted(tasks), list(FILES)
    number = 0
    for repetition in range(1, rounds + 1):
        rng.shuffle(names)
        for i, name in enumerate(names):
            shift = (i + repetition) % len(languages)
            for lang in languages[shift:] + languages[:shift]:
                number += 1
                yield dict(id=f"{number:03}", task=name, kind=tasks[name]["kind"],
                           lang=lang, repetition=repetition)


def prepare(xumi, cache, suite, root, workers, *, practice=False):
    folders = {}
    for item in sorted(suite.glob("*/*/case.json")):
        directory = item.parent
        name = directory.relative_to(suite).as_posix()
        if not re.fullmatch(f"{LABEL}/{LABEL}", name):
            raise ValueError(name)
        folders[name] = directory
    if not folders:
        raise ValueError("expected SUITE/<direction>/<task>/case.json")
    counts = {}
    for directory in folders.values():
        counts[directory.parent.name] = counts.get(directory.parent.name, 0) + 1
    if not practice and (len(counts) < 3 or min(counts.values()) < 3):
        raise ValueError("need three or more tasks per direction in at least three directions")
    root.mkdir(parents=True)
    shutil.copyfile(xumi, root / "xumi")
    (root / "xumi").chmod(0o500)
    paths = tools(root / "xumi", cache)
    for name, directory in folders.items():
        dest = root / "sealed" / name
        data = manifest(directory)
        dest.mkdir(parents=True)
        for file in ["task.md", "case.json", *(c["tb"] for c in data["cases"])]:
            shutil.copyfile(directory / file, dest / file)
        for stage in STAGES:
            (dest / stage).mkdir()
            for file in FILES.values():
                shutil.copyfile(directory / stage / file, dest / stage / file)
        folders[name] = dest
    tasks = validate(paths, folders, workers)
    jobs = list(schedule(tasks, rounds=1 if practice else 3))
    for job in jobs:
        packet = root / job["id"]
        (packet / "draft").mkdir(parents=True)
        file = FILES[job["lang"]]
        shutil.copyfile(folders[job["task"]] / "start" / file, packet / "draft" / file)
        shutil.copyfile(Path(__file__).with_name("trial.py"), packet / "trial.py")
    (root / "manifest.json").write_text(json.dumps(dict(practice=practice, paths=paths,
                                                        jobs=jobs, tasks=tasks), ensure_ascii=False))
