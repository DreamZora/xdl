"""Generate stimuli and expectations independently of the two candidate submissions."""
from random import Random
from pathlib import Path


def station_source(edit):
    text = Path(__file__).with_name("station").joinpath("publish.xdl").read_text()
    if edit == "rename":
        return "// another checkout\n\n" + text
    if edit == "rewire":
        return text.replace("reading=east", "reading=west")
    if edit == "extra":
        return (text.replace("        next ready = good",
                             "        inst repeat_y = station[W=W](clk=clk, rst=rst, reading=y.sample)\n"
                             "        next ready = good")
                    .replace("b = y.sample", "b = repeat_y.sample"))
    if edit != "base":
        raise ValueError(edit)
    return text


def rows(top, w, edit):
    assert top in ("publish", "badge")
    if top == "publish":
        pins, outputs, delays = ["west", "east", "north", "good"], ["a", "b", "c", "valid"], [1]*4
        src = [0, 0 if edit == "rewire" else 1, 2, 3]
        if edit == "extra":
            delays[1] = 2
    else:
        pins, outputs = ["token", "granted", "status"], ["issue", "grant", "board"]
        delays = [1 if edit == "old" else 2, 2 if edit == "answer" else 1, 1]
        src = [0, 1, 0 if edit == "draft" else 2]

    def observe():
        return {pin: history[-delay][index] if len(history) >= delay else 0
                for pin, delay, index in zip(outputs, delays, src)}

    history = []
    rng = Random(113000 + w)
    for t in range(67):
        values = [rng.getrandbits(1 if k in ("granted", "good") else w) for k in pins]
        if t == 1:
            values = [0, 1, 1, 1][:len(pins)]
        inputs = dict(zip(pins, values))
        inputs["rst"] = int(t in (0, 16, 17, 53))
        before = observe()
        if inputs["rst"]:
            history.clear()
        else:
            history.append(values)
        yield {"inputs": inputs, **({"before": before} if t else {}), "expect": observe()}
