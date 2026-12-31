"""SystemVerilog lowering for a checked single-domain 1R1W memory."""

from .names import sv_id


def declare(name, ram, *, mark):
    storage = "wire" if ram.read.mode == "read_now" else "reg"
    return [
        f"    reg [{ram.width-1}:0] {sv_id(name)} [0:{ram.depth-1}];" + mark(ram.at),
        f"    {storage} [{ram.width-1}:0] {sv_id(ram.read.name)};" + mark(ram.read.at),
    ]


def emit(name, ram, edge, trigger, reset, expression, *, mark, target="sv"):
    # No reset loop over the array. Inhibit writes during reset and reset
    # only a registered read result. A single-bit word is still a vector.
    r, w = ram.read, ram.write
    array, result = sv_id(name), sv_id(r.name)
    prefix = f"xumi${name}$ram$"
    ra, wa, data, mask, we, word = (prefix + field for field in
                                   ("ra", "wa", "data", "mask", "we", "word"))
    width, depth = ram.width, ram.depth
    enable = f"({expression(w.enable)} && {wa} < {depth})"
    if reset:
        enable = f"!({reset}) && {enable}"
    lines = [
        f"    wire [{ram.address_width-1}:0] {ra} = {expression(r.address)};" + mark(r.address.at),
        f"    wire [{ram.address_width-1}:0] {wa} = {expression(w.address)};" + mark(w.address.at),
        f"    wire [{width-1}:0] {data} = {expression(w.data)};",
        f"    wire {we} = {enable};",
        f"    wire [{width-1}:0] {word} = {ra} < {depth} ? {array}[{ra}] : {width}'d0;",
    ]
    if w.mask:
        lines.append(f"    wire [{width-1}:0] {mask} = {expression(w.mask)};")
        i = prefix + "i"
        if target == "v":
            lines.append(f"    integer {i};")
    lines.append(f"    always @({edge}) begin" + mark(w.at))
    if w.mask:
        declaration = "" if target == "v" else "integer "
        lines += [
            f"        for ({declaration}{i} = 0; {i} < {width}; {i} = {i} + 1)",
            f"            if ({we} && {mask}[{i}]) {array}[{wa}][{i}] <= {data}[{i}];",
        ]
    else:
        lines.append(f"        if ({we}) {array}[{wa}] <= {data};")
    lines.append("    end")
    if r.mode == "read_now":
        lines.append(f"    assign {result} = {word};" + mark(r.at))
        return lines
    value = word
    if r.mode == "read_new":
        merged = f"(({data} & {mask}) | ({word} & ~{mask}))" if w.mask else data
        value = f"({we} && {ra} == {wa}) ? {merged} : {word}"
    lines.append(f"    always @({trigger}) begin" + mark(r.at))
    if reset:
        lines.append(f"        if ({reset}) {result} <= {width}'d0;")
    branch = "else " if reset else ""
    lines += [f"        {branch}if ({expression(r.enable)}) {result} <= {value};", "    end"]
    return lines
