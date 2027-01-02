"""Attach independent state and truth observations to their real output electrodes."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path
import re

from frames import check
from readback import reject
from tiles import split


def validate(functions, state, rows):
    ends = {r["id"]:r for r in rows}
    electrodes = {r["root"] for r in rows}
    registers = {r["root"] for r in rows if r["group"]=="register"}
    check(len(registers)==72 and registers==state.keys(),"register coverage")
    all_pins = {r["id"] for r in rows if r["kind"]=="logic_input"}
    counts, seen = Counter(), set()
    claimed = defaultdict(dict)
    owners = {}
    shared = 0
    for root,fields in sorted(state.items()):
        x,y,lane = split(root)
        position = x,y,int(lane[1:])//2
        check(fields and len(fields)==len(dict(fields)), "state field")
        for p,v in fields:
            if p in owners:
                check(owners[p]==(position,v),"state conflict")
                shared += 1
            else:
                claimed[root][p] = v
                owners[p] = position,v
    register_count = len(owners)
    for name,item in functions.items():
        loc,z,q = re.fullmatch(r"(x\d+y\d+)z([0-3])q([01])",name).groups()
        lane = str(int(z)*2+int(q))
        out = item["output"]
        register = loc+"_q"+lane
        route = loc+("_fx" if item["kind"]=="M_FX" else "_f")+lane
        check(route==out and item["routed"]==(out in electrodes),"output identity")
        check(item["routed"] or item["registered"],"unused function")
        if item["registered"]:
            check(register in registers,"missing local register")
        destination = out if item["routed"] else register
        inputs = item["inputs"]
        check(len(inputs)==len(set(inputs)) and seen.isdisjoint(inputs),"reused input")
        for pin in inputs:
            check(pin in ends and pin.startswith(f"{loc}_slice[{z}].") and
                  ends[pin]["kind"] in ("logic_input","direct_data"), "wrong function input")
            if ends[pin]["kind"]=="direct_data":
                check(item["kind"]=="M_FX" and pin.endswith(".mi[0]"),"wrong MI")
        check(len(item["truth"])==1<<len(inputs) and set(item["truth"])<={"0","1"},"truth extent")
        seen.update(inputs)
        counts[item["kind"]]+=1
        for p,v in item["writes"]:
            check(p not in owners,"function conflict")
            claimed[destination][p] = v
            owners[p] = name,v
    check(counts=={"M_F":27,"M_FX":10,"L_F":51} and len(seen)==339 and all_pins<=seen,
          "function coverage")
    return dict(claimed),dict(registers=len(state), state_bits=register_count, shared_claims=shared,
                 functions=counts, inputs=len(seen), logic_bits=len(owners)-register_count)


def attach(plan, rows):
    check(len(plan["paths"])==460,"site projection requires the complete routing window")
    functions = json.loads(Path("/functions.json").read_bytes())
    check(functions["schema"]==1 and functions["target"]=="yadan_monitor/timing-23","logic identity")
    functions = functions["functions"]
    state = json.loads(Path("/registers.json").read_bytes())["sites"]
    writes, stats = validate(functions,state,rows)
    bad = deepcopy(functions)
    first = next(iter(bad.values()))
    first["output"] = "other"
    a = reject("output identity",validate,bad,state,rows)
    bad = deepcopy(functions)
    first,second,*_ = bad.values()
    second["writes"].append(first["writes"][0])
    b = reject("function conflict",validate,bad,state,rows)
    bad = deepcopy(state)
    duplicate = Counter(p for fields in state.values() for p,_ in fields)
    item = next(row for fields in bad.values() for row in fields if duplicate[row[0]]==2)
    item[1] ^= 1
    c = reject("state conflict",validate,functions,bad,rows)
    check(validate(functions,state,rows)[0]==writes,"unrestored assignment")
    plan["sites"] = writes
    stats.update(rejected=[a,b,c], observed_outputs=len(writes))
    return stats
