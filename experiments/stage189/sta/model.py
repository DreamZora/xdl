"""Independent electrical model for the public one-byte clock fixture."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Corner:
    # Each pair is (early, late), in ps. Clock switches distinguish transitions.
    clock_pad: tuple[int, int]
    clock_rise: tuple[int, int]
    clock_fall: tuple[int, int]
    input_pad: tuple[int, int]
    input_wire: tuple[int, int]
    launch: tuple[int, int]
    output_wire: tuple[int, int]
    output_pad: tuple[int, int]
    setup: int
    hold: int


CORNERS = {
    "slow": Corner((8, 12), (2, 6), (12, 16), (5, 12), (6, 17),
                   (5, 25), (3, 10), (4, 9), 12, 5),
    "fast": Corner((4, 5), (1, 3), (1, 3), (3, 6), (3, 8),
                   (2, 10), (1, 4), (2, 4), 6, 7),
}


def decode(image):
    """The clock site, two pads and a storage element have no bypasses."""
    if len(image) != 1 or image[0] & 0xf0:
        raise ValueError("image length or reserved bits")
    cells = [
        "CLOCK_PAD cp (.A(clk), .Y(c));",
        "DATA_PAD dp (.A(d), .Y(i));",
        "OUT_PAD qp (.A(o), .Y(q));",
    ]
    for bit, cell in enumerate([
        "CLOCK_SWITCH tree (.A(c), .Y(s));",
        "DATA_SWITCH entry (.A(i), .Y(x));",
        "OUT_SWITCH route (.A(y), .Y(o));",
        "STORE ff (.D(x), .CK(s), .Q(y));",
    ]):
        if not image[0] & (1 << bit):
            raise ValueError(f"disabled bit {bit}: {cell}")
        cells.append(cell)
    return "\n".join(["module stage(input clk, input d, output q);",
                       "wire c, i, o, s, x, y;", *cells, "endmodule", ""])


def ns(ps):
    return f"{ps / 1000:.3f}"


def propagation(rise, fall):
    return f"""
        cell_rise (scalar) {{ values ("{ns(rise)}"); }}
        cell_fall (scalar) {{ values ("{ns(fall)}"); }}
        rise_transition (scalar) {{ values ("0.001"); }}
        fall_transition (scalar) {{ values ("0.001"); }}
    """


def buffer(name, rise, fall):
    return f"""
    cell ({name}) {{
        pin (A) {{ direction : input; }}
        pin (Y) {{
            direction : output;
            function : "A";
            timing () {{
                related_pin : "A";
                timing_sense : positive_unate;
                {propagation(rise, fall)}
            }}
        }}
    }}
    """


def constraint(check, delay):
    return f"""
        timing () {{
            related_pin : "CK";
            timing_type : {check}_rising;
            rise_constraint (scalar) {{ values ("{ns(delay)}"); }}
            fall_constraint (scalar) {{ values ("{ns(delay)}"); }}
        }}
    """


def library(name, late, gap):
    corner = CORNERS[name]
    cells = [buffer("CLOCK_SWITCH", corner.clock_rise[late], corner.clock_fall[late])]
    for model, bounds in [
            ("CLOCK_PAD", corner.clock_pad),
            ("DATA_PAD", corner.input_pad), ("DATA_SWITCH", corner.input_wire),
            ("OUT_SWITCH", corner.output_wire), ("OUT_PAD", corner.output_pad)]:
        cells.append(buffer(model, bounds[late], bounds[late]))
    hold = "" if gap else constraint("hold", corner.hold)
    return f"""library ({name}_{'max' if late else 'min'}) {{
    delay_model : table_lookup;
    time_unit : "1ns";
    capacitive_load_unit (1, pf);
    input_threshold_pct_rise : 50;
    input_threshold_pct_fall : 50;
    output_threshold_pct_rise : 50;
    output_threshold_pct_fall : 50;
    slew_lower_threshold_pct_rise : 20;
    slew_lower_threshold_pct_fall : 20;
    slew_upper_threshold_pct_rise : 80;
    slew_upper_threshold_pct_fall : 80;
    {''.join(cells)}
    cell (STORE) {{
        ff (IQ, IQN) {{
            clocked_on : "CK";
            next_state : "D";
        }}
        pin (CK) {{ direction : input; clock : true; }}
        pin (D) {{
            direction : input;
            {constraint("setup", corner.setup)}
            {hold}
        }}
        pin (Q) {{
            direction : output;
            function : "IQ";
            timing () {{
                related_pin : "CK";
                timing_type : rising_edge;
                timing_sense : non_unate;
                {propagation(corner.launch[late], corner.launch[late])}
            }}
        }}
    }}
}}
"""
