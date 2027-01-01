"""P1: keep the hardware fixed and change grade, timing constraint or profile."""
from .harness import HERE, SOURCE, edit, project
from .migration import fault
from .relay.oracle import PROFILES


def grades():
    # One complete direct declaration; each other grade changes four delay
    # ranges and the revision only. No geometry or mapping is inferred.
    base = (HERE / "devices/bramble/device.toml").read_text()
    for grade, span, short in (("swift", 890, 710), ("lark", 900, 40), ("moth", 830, 350),
                               ("finch", 780, 710), ("tern", 600, 570)):
        text = edit(base, 'revision = "moth"', f'revision = "{grade}"')
        for switch, before, after in (("mw", 830, span), ("me", 830, span),
                                       ("cw", 350, short), ("ie", 350, short)):
            text = edit(text, f"{switch} = [{before},{before}]", f"{switch} = [{after},{after}]")
        yield grade, text


def relay(kit):
    plain = project("relay")
    manifest = edit(plain["xumi.toml"], '[[config]]\nname = "plain"',
                    '[implementation]\nopt = "area-3"\n\n[[config]]\nname = "plain"')
    configured = manifest + 'implementation = { opt = "timing-3" }\n'
    # Preserve the first submission as a negative control. The synchronous
    # reset has its own timing declaration; its pin, clock and window are fixed.
    kit.run("relay/original-reset", kit.command, {**plain, "xumi.toml": configured},
            "project", "xumi.toml", "--write-lock",
            reject=("E_TIMING_TARGET", "beam_relay.rst", "bench.xumt"))
    plain["bench.xumt"] = edit(plain["bench.xumt"], "input rst relative", "reset rst relative")
    common = {**plain, "xumi.toml": manifest}
    files = {**plain, "xumi.toml": configured}
    bad = {**files, "beam_relay.xum": edit(files["beam_relay.xum"], "trim = t", "trim = p")}
    rebuilt = {**files, "aperture.xum": edit(files["aperture.xum"], "near ^ far",
                                               "(near & !far) | (!near & far)")}
    for name, design in (("baseline", files), ("cross", bad), ("fixed", files), ("rewrite", rebuilt)):
        kit.run("relay/source/"+name, kit.source, design, "relay", crossed=(name == "cross"))
    locked = kit.run("relay/lock", kit.lock, files)
    pins = (HERE / "relay/pins.json").read_text()
    devices = dict(grades())
    for grade, text in devices.items():
        root = "relay/device/"+grade+"/"
        kit.run(root+"check", kit.command, {SOURCE: text}, "device", "check", "data")
        kit.run(root+"compile", kit.command, {SOURCE: text}, "device", "compile", "data", "--out", "out")
        kit.run(root+"inspect", kit.command, {SOURCE: text}, "device", "inspect", "data",
                "--bit", "37", "--bit", "38", "--switch", "ie", "--site", "ivy")

    # Preserve both malformed inputs from the independent trial. A lone
    # positional delay still cannot identify which bound is missing.
    invalid = edit(devices["moth"], "ie = [350,350]", "ie = [350]")
    for name, text in (("single", invalid), ("both", edit(invalid, "me = [830,830]", "me = [830]"))):
        kit.run("relay/device/positional-"+name, kit.command, {SOURCE: text},
                "device", "check", "data", reject=("E_DEVICE_DATA", "device.toml"))

    for seed in (1, 7, 41):
        root = f"relay/{seed}/"

        def run(label, opt, grade="swift", source="cli", config="plain", design=files,
                period=1000, gap=0, **kwargs):
            text = devices[grade]
            timing = design["bench.xumt"]
            if period != 1000:
                timing = edit(timing, "clock clk = 1ns", f"clock clk = {period}ps")
            if gap:
                text = edit(text, "ie = [350,350]", "ie = {max=350}")
                if gap == 2:
                    text = edit(text, "me = [830,830]", "me = {max=830}")
            inputs = {**design, SOURCE: text, "pins.json": pins, "bench.xumt": timing}
            flags = ["--grade", grade, "--period", str(period)]
            if gap:
                flags += ["--gap"]
            if opt:
                flags += ["--profile", opt]
            return kit.run(root+label, kit.produce, inputs, "bramble", seed, config,
                           opt=opt, source=source, flags=flags, trial=(grade, period, gap), **kwargs)

        run("inherited", "area-3", source="project")
        run("config", "timing-3", source="config", config="diffuse")
        run("overridden", "balanced-2", config="diffuse")
        run("repaired", "balanced-2", same_as=root+"overridden")
        run("refactored", "balanced-2", design=rebuilt)
        if locked:
            bound = {**files, "xumi.lock": (kit.out / "relay/lock" / locked).read_bytes()}
            run("locked", "timing-3", design=bound, extra=["--locked"], reject=("E_LOCK", "--opt"))
            run("locked-restored", "area-3", design=bound, source="project", extra=["--locked"],
                same_as=root+"inherited")
        else:
            kit.blocked(root+"locked", "relay/lock")
        for label, opt, extra in (("unknown", "capacity-1", []), ("excess", "timing-4", []),
                                  ("duplicate", "area-2", ["--opt", "timing-1"])):
            run(label, opt, extra=extra, reject=("E_IMPLEMENT",))

        for grade in devices:
            for opt in PROFILES:
                run(grade+"-"+opt, opt, grade)
        for opt in PROFILES:
            run("tight-"+opt, opt, "moth", period=500)
            run("over-"+opt, opt, "moth", period=400, reject=("no eligible candidate", "-30"))
            run("gap-"+opt, opt, "moth", gap=1)
            run("both-gaps-"+opt, opt, "moth", gap=2, reject=("no eligible candidate", "missing"))
            run("complete-"+opt, opt, "moth", same_as=root+"moth-"+opt)

        run("cli-reverted", "timing-3", config="diffuse", source="config", same_as=root+"config")
        run("config-reverted", "area-3", config="diffuse", source="project", design=common,
            same_as=root+"inherited")
        run("unselected", None, source=None, design=plain)

        for name, origin, index, mask in (("bit37", "timing-3", 5, 32), ("bit24", "timing-3", 4, 1),
                                          ("truncated", "timing-3", None, 0),
                                          ("wrong-profile", "area-3", None, None)):
            key = root+"swift-"+origin
            if key not in kit.images:
                kit.blocked(root+name, key)
                continue
            image = bytearray(kit.images[key])
            if index is not None:
                image[index] ^= mask
            elif mask == 0:
                image.pop()
            kit.run(root+name, fault, image, "bramble", ["--grade", "swift", "--profile", "timing-3"])
