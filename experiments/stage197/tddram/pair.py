"""Data-only projection of a six-input table beside the RAM observation point."""
import json

from ..tdpins.compare import run
from ...evidence_output import save_report
from ...stage133bind.sandbox import libs

FUNCTION = 0x62D983B2A6C50962


def produce(kit, dest):
    from .compare import HERE
    exe = kit/"xumi"
    pins = json.loads((HERE/"pins.json").read_text())
    pins["pins"].update(e="e", f="f", view="view")
    save_report(dest/"pair.json", json.dumps(pins, indent=2)+"\n")
    prefix = ["--ro-bind", exe, "/xumi", *libs([exe]), "--ro-bind", HERE/"pair.xum", "/pair.xum",
              "--ro-bind", dest/"pair.json", "/pins.json",
              "--ro-bind", dest/"native/first/data.hex", "/data.hex"]
    for name, bit in (("local",None),("conflict",None),("neighbor",None),
                      ("edit",63),("row0",0),("row32",32),("rollback",None)):
        model = name if name in ("local","conflict") else "relocated"
        work = dest/"pair"/name
        work.mkdir(parents=True)
        value = FUNCTION if bit is None else FUNCTION ^ (1 << bit)
        proc = run([*prefix, "--ro-bind", dest/"model"/model, "/data",
                    "--bind", work, "/work", "--chdir", "/work", "/xumi", "implement",
                    "/pair.xum", "-P", f"T={value}", "--image", "DATA=/data.hex", "--pins", "/pins.json",
                    "--device-data", "/data", "--seed", "1", "--out", "delivery"], work/"error.log")
        if name == "conflict":
            if proc.returncode != 1 or "E_IMPLEMENT" not in proc.stderr or (work/"delivery").exists():
                raise ValueError("expected co-occupancy rejection")
        elif proc.returncode or json.loads(proc.stdout)["implementation"] != "native":
            raise ValueError("delivery failed "+name)
        print("pair", name, "exit", proc.returncode,flush=True)
