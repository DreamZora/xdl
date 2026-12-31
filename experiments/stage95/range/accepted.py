"""Check the selected library without updating independent evidence in place."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage78lang.replay import call, require
from ...stage94 import spec
from ..clients import __main__ as clients
from ..hold import __main__ as hold
from .__main__ import HERE


def run(exe, lib):
    result = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = [exe, HERE/"Field.xum", "--library-root", lib, "--emit", "ir"]
        for param, diagnostic in (("N=9", "select_range.xum:5:3: E_CONSTRAINT: N <= W"),
                                  ("K=0", "Field.xum:3:38: E_PARAM:")):
            err = call(work, *cmd, "-P", param, fails=True)
            require(diagnostic in err, err)
        hold.history()
        old = json.loads((hold.HERE/"results.json").read_text())["cases"]
        for width in (None, *hold.WIDTHS):
            key = f"reader_{width}" if width else "loom"
            new = hold.score(work, exe, "reuse", width, library=lib)
            prior = old[key]["reuse"]
            for field in prior.keys() - {"nodes", "hardware"}:
                require(new[field] == prior[field], (key, field))
            result[key] = dict(nodes=new["nodes"], area=new["hardware"])
        previous = json.loads(clients.ARCHIVE.read_text())
        for key in (*spec.ARRAY, "admission"):
            new = clients.run(work, exe, lib, key)
            area = new.pop("variants")
            original = previous[key].pop("variants")
            require(clients.archived_fields(new) == previous[key] and area.keys() == original.keys(), key)
            for variant in original:
                for fmt in original[variant]:
                    require(area[variant][fmt]["flops"] == original[variant][fmt]["flops"], key)
            result[key] = area
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--library-root", type=Path, default=Path("stdlib"))
    args = parser.parse_args()
    observed = run(args.compiler.resolve(strict=True), args.library_root.resolve(strict=True))
    print(json.dumps(observed, indent=2, sort_keys=True))
