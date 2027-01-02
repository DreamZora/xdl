"""Exercise four physical balls and three internal probes on one compiled graph."""
import argparse
import json
from pathlib import Path
import subprocess

from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from experiments.through197.kits.models import check_bundle
from . import xc7_io as io, xc7_transport as packets
from .common import check

DEVICE = packets.PART / "with-pads"
PACKAGE = "cpg236-and-internal-taps"
JOIN = {"CLBLL_L_A3": "IMUX_L0", "CLBLL_L_A5": "IMUX_L9",
        "INT_L_X2Y25.LOGIC_OUTS_L8": "LOGIC_OUTS_L8"}


def route_map(bundle):
    desc = json.loads(bundle["report.json"])["device_bindings"]
    wires = desc["wires"]
    switches = {(s["from"], s["index"]): (wires[s["from"]], wires[s["to"]], s["name"])
                for s in desc["switches"]}
    layout = json.loads(bundle["layout.json"])
    placements = [desc["sites"][i]["name"] for i in layout["sites"]]
    return placements, {net: sorted(switches[tuple(hop)] for hop in path)
                        for net,path in layout["routes"].items()}


def verify_union(pack, original, pad_pack):
    def sites(package):
        device, names = package["device"], package["bindings"]
        rows = {}
        for site in device["sites"]:
            fields = dict(site)
            fields["resources"] = [names["resources"][i] for i in site["resources"]]
            fields["pins"] = {name: names["wires"][index] for name,index in site["pins"].items()}
            check("site duplication", site["name"] in rows, False)
            rows[site["name"]] = fields
        return rows

    def switches(package):
        graph, labels = package["graph"], package["bindings"]
        wires = labels["wires"]
        rows = {}
        for sw in labels["switches"]:
            edge = graph["edges"][sw["from"]][sw["index"]]
            a,b = wires[sw["from"]], wires[sw["to"]]
            start = edge["start"]
            settings = graph["writes"][start:start+edge["count"]]
            check("switch duplication", sw["name"] in rows, False)
            rows[sw["name"]] = (a, b, settings, edge["invert"], edge["delay_ps"])
        return rows

    before = sites(original)
    pads = sites(pad_pack)
    common = before.keys() & pads.keys()
    check("shared table", sorted(common), [io.LOGIC])
    common_site = pads.pop(io.LOGIC)
    common_site["pins"]["O"] = "CLBLL_L_A"
    check("same physical table", common_site == before[io.LOGIC], True)
    check("joint site inventory", sites(pack) == before | pads, True)
    edges = switches(original)
    for name, (a,b,*rest) in switches(pad_pack).items():
        check("distinct programmable arcs", name in edges, False)
        edges[name] = (JOIN.get(a,a), JOIN.get(b,b), *rest)
    check("joint switch inventory", switches(pack) == edges, True)
    check("same transfer", pack["device"]["recipe"] == original["device"]["recipe"], True)
    check("pools", pack["bindings"]["pools"], original["bindings"]["pools"])


def reconcile_pads(files, pins, result, baseline):
    sites, routes = route_map(files)
    old_sites, prior = route_map(baseline)
    check("physical sites", sites, old_sites)
    check("shared location", sites.count(io.LOGIC), 1)
    check("netlist", files["circuit.json"] == baseline["circuit.json"], True)
    cells = json.loads(files["circuit.json"])["cells"]
    lut, = [cell for cell in cells if cell["kind"] == "lut"]
    nets = {str(cell["outputs"]["O"]): pins[cell["name"]] for cell in cells if cell["kind"]=="input"}
    check("actual pin indexes", sorted(lut["inputs"]), ["I2","I4"])
    extra = {str(lut["outputs"]["O"]): ("CLBLL_L_A","LOGIC_OUTS_L8")}
    for index, field in (("I2","a3"),("I4","a5")):
        net = str(lut["inputs"][index])
        check("net "+index, nets[net], result[field])
        terminal = "CLBLL_L_A3" if index == "I2" else "CLBLL_L_A5"
        extra[net] = (JOIN[terminal], terminal)
    check("net identities", sorted(routes), sorted(prior))
    for net, path in routes.items():
        old = [(JOIN.get(a,a),JOIN.get(b,b),name) for a,b,name in prior[net]]
        bridge, = [edge for edge in path if edge[:2] == extra[net]]
        check("route continuity "+net, path, sorted(old+[bridge]))


def bundle(folder):
    return {p.name:p.read_bytes() for p in (folder/"work/out").iterdir()}


def exercise(kit, report):
    data = (DEVICE / "device.toml").read_bytes()
    receipt = report["compile"] = kit.command(kit.out / "joint-pack",{SOURCE:data},
                                               "device","compile","data","--out","out")
    check("combined counts", [receipt[k] for k in ("sites","wires","switches")],[154,315,198])
    pack = (kit.out/"joint-pack/work/out/device.pir.json").read_bytes()
    pad_root = kit.out.parent / "xc7-io"
    old = (kit.out / "pack/work/out/device.pir.json").read_bytes()
    pad = (pad_root / "compile/work/out/device.pir.json").read_bytes()
    verify_union(json.loads(pack), json.loads(old), json.loads(pad))
    taps = json.loads((kit.out/"report.json").read_text())
    pads = json.loads((pad_root/"report.json").read_text())
    check("controls ready", (taps["status"],pads["status"]),("pass","pass"))
    results = report["runs"] = []
    for scope, samples, source in (("internal",taps,kit.out), ("io",pads,pad_root)):
        for item in samples["deliveries"]:
            label = item["label"]
            prefix = scope+"-"+label
            design = "qualify" if scope=="io" else label.split("-")[1]
            manifest = json.loads((DEVICE/(design+".json")).read_text())
            prior = source/label
            cmd = json.loads((prior/"command.json").read_bytes())["argv"][1:]
            check("reference command", cmd[:2], ["implement", design+".xum"])
            inputs = {PACK:pack}
            for name in (design+".xum", "rows.hex"):
                path = prior/"work"/name
                if path.exists():
                    inputs[name] = path.read_bytes()
            pins = json.loads((prior/"work/pins.json").read_text())["pins"]
            if label.startswith("base-") or label=="direct":
                check("binding",manifest["pins"],pins)
            check("mixed boundary",manifest["package"],PACKAGE)
            inputs["pins.json"] = json.dumps(dict(manifest,pins=pins))
            result = kit.command(kit.out/prefix,inputs,*cmd)
            files = bundle(kit.out/prefix)
            baseline = bundle(prior)
            check_bundle(result, files, inputs["pins.json"])
            check("same device",result["data_sha256"],receipt["data_sha256"])
            payload, crc = packets.parse(files["image.bit"])
            if scope == "internal":
                check("same transfer "+label, files["image.bit"] == baseline["image.bit"],True)
                check("circuit "+label,files["circuit.json"]==baseline["circuit.json"],True)
                check("layout "+label,route_map(files) == route_map(baseline),True)
            else:
                check("unchanged FDRI "+label,payload==baseline["image.bit"],True)
                reconcile_pads(files,pins,item,baseline)
            results.append(dict(label=prefix, bytes=len(files["image.bit"]), crc32c=f"{crc:08x}",
                                switches=result["switches"], timing=result["timing"]))
    check("workload count",len(results),20)
    cmd = ("implement",io.TOP,"--pins","pins.json","--device-data","data","--seed","1","--out","out")
    manifest = json.loads((DEVICE/"qualify.json").read_text())
    original = (io.HERE/io.TOP).read_bytes()
    missing = b"".join(line for line in data.splitlines(keepends=True)
                       if not line.lstrip().startswith(b'{name="CLBLL_L.CLBLL_L_A3.CLBLL_IMUX0"'))
    check("fault removed one line",data.count(b"\n") - missing.count(b"\n"),1)
    report["faults"] = {}
    for name, config, binding, why in (
        ("missing", {SOURCE:missing}, manifest, "E_IMPLEMENT"),
        ("wrong", {PACK:pack}, json.loads((io.HERE/"pins.json").read_text()), "part/package mismatch"),
        ("busy", {PACK:pack}, dict(manifest, pins=dict(manifest["pins"],b="K17")), "already used"),
    ):
        report["faults"][name] = kit.command(kit.out/("joint-"+name), {**config,io.TOP:original,
                "pins.json":json.dumps(binding)},*cmd,reject=[why])
    kit.command(kit.out/"joint-return", {PACK:pack,io.TOP:original,"pins.json":json.dumps(manifest)},*cmd)
    check("rollback",bundle(kit.out/"joint-return")["image.bit"]==bundle(kit.out/"io-direct")["image.bit"],True)
    report.update(status="pass",board="not_run",full_bitstream="not_run")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("xumi", type=Path)
    cli.add_argument("work", type=Path)
    args = cli.parse_args()
    result = dict(revision=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),status="failed")
    try:
        exercise(Kit(args.xumi,args.work,"interpreter"),result)
    except Exception as exc:
        result["failure"] = str(exc)[:900]
        raise
    finally:
        emit(args.work/"pads.json",result)


if __name__ == "__main__":
    main()
