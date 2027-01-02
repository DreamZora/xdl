"""Generate independent clock controls on other layouts, without a target image."""
import json
from pathlib import Path
from frames import check
from survey import census, target, kind, metadata


def jobs():
    source = target()
    layouts, _, _ = census(source)
    eligible = {name:points for name,points in layouts.items() if name.startswith("yadan_monitor/")}
    singles = {s for s in source if kind(s) not in ("clk_s","clk","gclk")}
    grouped = {s for s in source if kind(s) in ("clk_s","gclk")}
    plans = {}
    for _ in range(2):
        remaining = singles.copy()
        required = grouped.copy()
        while remaining or required:
            name = max(eligible,key=lambda n:(len(remaining & eligible[n]),len(required & eligible[n]),n))
            choices = eligible.pop(name)
            individual = sorted(choices & remaining)
            group = choices & required
            check(individual or group, "missing witness")
            plans[name] = dict(singles=individual, groups=sorted(group))
            remaining -= choices
            required -= choices
    result = {}
    for i,(name,plan) in enumerate(plans.items()):
        jobs = {"base":[]}
        for j,dest in enumerate(plan["singles"]):
            jobs["arc"+str(j)] = [dest]
        for label in ("clk_s", "gclk"):
            shared = [s for s in plan["groups"] if kind(s) == label]
            if not shared:
                continue
            jobs[label+"all"] = shared
            if i == 0:
                examples = {}
                for node in shared:
                    examples[metadata(node) if label=="clk_s" else kind(source[node])] = node
                for j,example in enumerate(examples.values()):
                    jobs[label+str(j)] = [example]
        jobs["restore"] = []
        result[f"a{i:02d}"] = name,jobs
    return source,result


def remove(text, source, cuts):
    plan = text[text.index("Pnl Version:"):]
    for dest in cuts:
        line = "\t\t\t"+source[dest].replace("_",".",1)+","+dest.replace("_",".",1)+";\n"
        check(plan.count(line) == 1, "missing unique edge")
        plan = plan.replace(line, "")
    return plan


def main():
    source, plans = jobs()
    total = 0
    for label,(name,edits) in plans.items():
        text = Path("/history",name).read_text()
        for job,cuts in edits.items():
            stem = label+"_"+job
            with Path("/out",stem+".pnl").open("x") as dest:
                dest.write(remove(text,source,cuts))
            with Path("/out",stem+".adc").open("xb") as dest:
                dest.write(Path("/serial.adc").read_bytes())
            total += 1
    print(json.dumps(dict(layouts=len(plans),controls=total)))


if __name__ == "__main__":
    main()
