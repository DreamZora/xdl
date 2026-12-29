"""Run the frozen stage-94 inputs and independent oracle through SpinalSim."""
from pathlib import Path
import subprocess

from experiments.stage94.spec import IDS, cases, ports


def vectors(work, key):
    inputs, outputs = ports(key)
    with (work / f"{key}.txt").open("w") as f:
        for group in (inputs, outputs):
            print(*(f"{name}:{bits}" for name, bits in group.items()), file=f)
        steps = pre = 0
        for values, before, after in cases(key):
            row = [1 if name == "clk" else values[name] for name in inputs]
            if before is not None:
                row.extend(before[name] for name in outputs)
                pre += 1
            row.extend(after[name] for name in outputs)
            print(*row, file=f)
            steps += 1
    return f"PASS {key} pre={pre} post={steps}"


def main():
    src = Path(__file__).resolve().parents[1]
    root = Path("target/stage94/spinal").resolve()
    jars = root / "jars"
    plugin = jars / "spinalhdl-idsl-plugin_2.13-1.15.1.jar"
    work = root / "native"
    work.mkdir(exist_ok=True)
    expected = [vectors(work, key) for key in IDS]
    java = ["java", "-XX:ActiveProcessorCount=2", f"-Djava.io.tmpdir={work}", "-cp"]
    subprocess.run([*java, f"{jars}/*", "scala.tools.nsc.Main", "-usejavacp",
                    f"-Xplugin:{plugin}", "-Xplugin-require:idsl-plugin",
                    *sorted(src.glob("*.scala")), src / "native/Replay.scala"],
                   cwd=work, check=True)
    path = work / "run.log"
    with path.open("w") as log:
        run = subprocess.run([*java, f".:{jars}/*", "Replay", *IDS],
                             cwd=work, stdout=log, stderr=subprocess.STDOUT)
    lines = path.read_text().splitlines()
    if run.returncode:
        raise SystemExit(f"SpinalSim failed (full log: {path})\n" + "\n".join(lines[-30:]))
    for line in lines:
        if "is neither '0' or '1'" in line:
            raise RuntimeError(line)
    actual = [line for line in lines if line.startswith("PASS ")]
    if actual != expected:
        raise RuntimeError(f"Missing or incomplete SpinalSim result: {actual}")
    print(*actual, sep="\n")


if __name__ == "__main__":
    main()
