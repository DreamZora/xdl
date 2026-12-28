"""Make independent copies so the real package and lock are never rewritten."""
from . import require


def change(path, old, new):
    text = path.read_text()
    require(old in text, (path, old))
    path.write_text(text.replace(old, new))


def mutate(local, top, fault):
    manifest = local / "package.toml"
    model = local / f"Lab{top}.v"
    if fault in ("swap", "rerouted"):
        change(manifest, 'D = "d", TAG = "tag"', 'D = "tag", TAG = "d"')
        if fault == "rerouted":
            # A second swap plus reversing both reset constants masks the mismatch.
            change(manifest, 'Q = "q", TAG_Q = "tag_q"', 'Q = "tag_q", TAG_Q = "q"')
            change(model, "2'b10", "2'b01")
    elif fault == "blocked_reset":
        change(model, "if (CLR)", "if (CLR && EN)")
    elif fault == "free_run":
        change(model, "else if (EN)", "else")
    elif fault == "early":
        if top == "Tagged":
            change(model, " = tail;", " = head;")
        else:
            change(model, "history[5:4]", "history[3:2]")
    elif fault == "wrong_edge":
        change(model, "negedge", "posedge")
    else:
        require(not fault, fault)
    return model
