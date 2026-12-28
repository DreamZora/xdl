"""Select specializations by logical membership, then substitute complete leaf bodies."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from xdl_tools.extensions import file_digest
from .contract import contract, instance
from .schema import require, pin_connections
from .verify import elaborate, verify


def read_project(args, selection):
    command = [args.compiler, args.top]
    for path in args.lib:
        command.extend(["--lib", path])
    for pair in args.param:
        command.extend(["-P", pair])
    owners = {}
    for prefix, pkg in selection.packages.items():
        for name in pkg.libraries:
            owners[f"{prefix}.{name}"] = pkg
    for key, path in sorted(selection.libraries.items()):
        command.extend(["--library", f"{key}={path}"])

    def emit(kind):
        try:
            run = subprocess.run([*command, "--emit", kind], capture_output=True)
        except OSError as exc:
            raise ValueError(f"E_COMPILE: {exc}") from exc
        require(run.returncode == 0, run.stderr.decode(errors="replace"), "E_COMPILE")
        return run.stdout if kind == "v" else json.loads(run.stdout)

    inventory = emit("sources")
    require(inventory["format"] == "xdl-sources-v1", "unsupported source inventory", "E_COMPILE")
    files, members = {}, {}
    for row in inventory["files"]:
        path = row["path"]
        files[path] = row["sha256"]
        key = row.get("key")
        if not key:
            continue
        resolved = Path(path).resolve()
        require(key in owners and resolved in owners[key].files.values(),
                f"{key}: undeclared library input {path}", "E_CONTRACT")
        if row["kind"] == "library":
            require(resolved == selection.libraries[key], f"{key}: wrong library {path}", "E_CONTRACT")
        elif row["kind"] == "module" and row["public"]:
            members[path] = key + "." + row["name"]
    ir, mapping, rtl = emit("ir"), emit("map"), emit("v")
    require(ir.get("format") == "xdl-project-v1", "no library instance in project", "E_SELECT")
    require(mapping["format"] == "xdl-rtl-map-v1" and mapping["top"] == ir["top"] and
            mapping["definitions"].keys() == ir["definitions"].keys() and
            mapping["outputs"]["v"]["sha256"] == sha256(rtl).hexdigest() and
            mapping["sources"] == files, "inconsistent compiler outputs", "E_COMPILE")
    return ir, mapping, rtl.decode(), members


def model_file(key, binding, pkg, models):
    if "model" in binding:
        path = pkg.files[binding["model"]]
        expected = pkg.hashes[path]
    else:
        require(key in models, f"{key}: missing --model {key}=FILE", "E_MODEL")
        path = models.pop(key)
        expected = binding["model_sha256"]
    require(path.is_file() and file_digest(path) == expected, f"{key}: missing or changed model {path}", "E_MODEL")
    return {"path": str(path), "sha256": expected}


def choose(args, selection, ir, mapping, members):
    by_member, by_definition = defaultdict(dict), defaultdict(list)
    for prefix, pkg in selection.packages.items():
        for name, spec in pkg.bindings.items():
            by_member[spec["logical"]][f"{prefix}.{name}"] = spec, pkg
    for path, definition in mapping["paths"].items():
        by_definition[definition].append(path)
    selected = set(args.select)
    require(len(selected) == len(args.select), "duplicate --select", "E_SELECT")
    models, used = {}, set()
    for arg in args.model:
        key, sep, name = arg.partition("=")
        require(sep and name and key not in models, f"invalid or duplicate --model {arg}", "E_MODEL")
        models[key] = Path(name).resolve()
    definitions, instances = {}, {}
    for ident, block in ir["definitions"].items():
        logical = members.get(block["source"])
        if logical not in by_member:
            continue
        paths = by_definition[ident]
        context = f"{logical} ({block['source']}, {', '.join(paths)})"
        entries = by_member[logical]
        choices = {k for k, (s, _) in entries.items()
                   if s["device"] == args.device and s["parameters"] == block["parameters"]}
        forced = choices & selected
        candidates = forced or choices
        require(len(candidates) == 1 and paths,
                f"{context}: {args.device} {block['parameters']}, candidates {sorted(candidates)}, "
                f"registered {sorted(entries)}", "E_SELECT")
        key, = candidates
        binding, pkg = entries[key]
        used.add(key)
        try:
            names = contract(block, mapping["definitions"][ident], binding)
            model = model_file(key, binding, pkg, models)
            definitions[ident] = {
                **binding, "cell_parameters": binding.get("cell_parameters", {}),
                "binding": key, "model": model, "ports": names, "source": block["source"], "at": block["at"],
                "verification": {"status": "not_run", "cases": 0},
            }
            for path in paths:
                info = instance(path, ident, mapping, binding)
                instances[path] = dict(info, binding=key)
        except ValueError as exc:
            raise ValueError(f"{context} {key}: {exc}") from exc
    require(not selected - used, f"unused --select {sorted(selected-used)}", "E_SELECT")
    require(definitions, f"no matching logical members for {args.device}", "E_SELECT")
    require(not models, f"unused --model {sorted(models)}", "E_MODEL")
    return definitions, instances


def named(values):
    return ", ".join(f".{k}({v})" for k, v in sorted(values.items()))


def render(original, mapping, definitions, instances, check):
    lines = original.splitlines(keepends=True)
    modules = {k: d["v"] for k, d in mapping["definitions"].items()}
    occupied = {d["name"] for d in modules.values()}
    result, cursor = [], 0
    for ident in sorted(definitions, key=lambda k: modules[k]["line"]):
        entry = definitions[ident]
        module = modules[ident]["name"]
        first = modules[ident]["line"] - 1
        require(entry["cell"] not in occupied, f"{ident}: conflicting cell name", "E_PIN")
        require(cursor <= first and lines[first].startswith(f"module {module}("),
                f"{ident}: invalid module location", "E_COMPILE")
        try:
            last = lines.index("endmodule\n", first) + 1
            body = lines.index(");\n", first, last) + 1
        except ValueError as exc:
            raise ValueError(f"E_COMPILE: {ident}: unsupported module header") from exc
        pins = pin_connections(entry, entry["ports"])
        params = named(entry["cell_parameters"])
        cell = entry["cell"] + (f" #({params})" if params else "")
        physical = f"    {cell} physical({named(pins)});  // xdl: {entry['logical']}\n"
        result.extend(lines[cursor:body])
        entry.update(rtl_line=len(result)+1, pins=pins)
        result.extend([physical, lines[last-1]])
        cursor = last
        if check:
            try:
                entry["verification"] = verify(
                    entry, entry["ports"], "".join(lines[first:last]),
                    "".join(lines[first:body]) + physical + lines[last-1], module, entry["model"]["path"])
            except ValueError as exc:
                paths = [p for p, i in instances.items() if i["definition"] == ident]
                raise ValueError(f"{entry['binding']} {entry['source']} {paths}: {exc}") from exc
    for inst in instances.values():
        inst["rtl_line"] = definitions[inst["definition"]]["rtl_line"]
    result.extend(lines[cursor:])
    text = "".join(result)
    if check:
        elaborate(text, [d["model"]["path"] for d in definitions.values()], modules[mapping["top"]]["name"])
    return text


def build(args, selection):
    ir, mapping, original, members = read_project(args, selection)
    definitions, instances = choose(args, selection, ir, mapping, members)
    bound = render(original, mapping, definitions, instances, args.verify)
    for path, digest in mapping["sources"].items():
        require(file_digest(Path(path)) == digest, f"source changed during binding {path}", "E_COMPILE")
    for d in definitions.values():
        model = d["model"]
        require(file_digest(Path(model["path"])) == model["sha256"], f"changed model {model['path']}", "E_MODEL")
    products = {"model.v": original.encode(), "bound.v": bound.encode()}
    report = {
        "format": "xdl-physical-bind-v1", "top": ir["top"], "device": args.device,
        "lock": selection.lock(), "sources": mapping["sources"], "definitions": definitions, "instances": instances,
        "sha256": {name: sha256(data).hexdigest() for name, data in products.items()},
    }
    products["binding.json"] = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
    return products
