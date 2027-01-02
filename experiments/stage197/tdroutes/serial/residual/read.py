"""Verify a frozen upgrade against the actual reference. No device model output."""
from pathlib import Path
import json
import tomllib

from frames import parse,check
from readback import reject
from pins import at


def verify(entry,observed):
    check(entry["codes"].count(observed)==1,"not unique")
    check(observed==[v for p,v in entry["writes"]],"wrong word")


def main():
    graph=tomllib.loads(Path("/model.toml").read_text())
    data=parse(Path("/target.bit").read_bytes(),"yadan_monitor")
    expected=json.loads(Path("/previous/upgrade.json").read_bytes())["upgrades"]
    old={s["to"]:s for s in graph["switches"]}
    total=high=new=wrong=0
    for dst,entry in expected.items():
        prior={w["bit"]:w["value"] for w in old[dst]["writes"]}
        check(old[dst]["from"]==entry["src"] and prior.items()<dict(entry["writes"]).items(),"original switch")
        values=[at(data,p) for p in entry["positions"]]
        verify(entry,values)
        total+=len(values)
        added={p:v for p,v in entry["writes"] if p not in prior}
        new+=len(added)
        high+=sum(added.values())
        reject("not unique",verify,entry|{"codes":entry["codes"]+[values]},values)
        for p in added:
            copy=values.copy()
            copy[entry["positions"].index(p)]^=1
            if entry["codes"].count(copy)!=1:
                reject("not unique",verify,entry,copy)
            else:
                reject("wrong word",verify,entry,copy)
            wrong+=1
        verify(entry,values)
    print(json.dumps(dict(total=total, old=total-new, additions=new, high=high,
                          wrong_values=wrong, duplicates=len(expected), restored=True)))


if __name__=="__main__":
    main()
