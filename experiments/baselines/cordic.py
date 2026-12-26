"""An independent real-valued check and a cycle-accurate integer CORDIC model."""
from decimal import Decimal, localcontext
from random import Random

SEED = 2026122602
SOURCES = ("examples/dsp/Cordic.xdl", "examples/dsp/CordicShift.xdl")
GRAPH = {"Cordic": {"sx": "CordicShift", "sy": "CordicShift"}, "CordicShift": {}}
INPUTS = dict(rst=1, valid_in=1, phase=16)
OUTPUTS = dict(ready_in=1, valid_out=1, cosine=16, sine=16,
               dbg_step=5, dbg_x=22, dbg_y=22, dbg_z=24)

STEPS = 16
LIMIT = 2  # Absolute error per coordinate, in units of 2**-14.
TURN = 1 << 16
PI = Decimal("3.141592653589793238462643383279502884197169399375105820974944592307816")


def constants():
    """Derive rounded binary angles and reciprocal gain without the DUT table."""
    with localcontext() as ctx:
        ctx.prec = 60
        gain = Decimal(1)
        angles = []
        for i in range(STEPS):
            t = Decimal(1) / (1 << i)
            gain *= (1 + t*t).sqrt()
            if i == 0:
                angle = PI / 4
            else:
                term = angle = t
                for j in range(1, 105):
                    term *= -t*t
                    angle += term / (2*j+1)
            angles.append(round(angle * (1 << 23) / PI))
        return round((1 << 20) / gain), tuple(angles)


INITIAL, ANGLES = constants()


def real_outputs(phase):
    """Evaluate sin and cos directly on [-pi, pi), with no quadrant remapping."""
    with localcontext() as ctx:
        ctx.prec = 60
        signed = (phase + TURN//2) % TURN - TURN//2
        x = signed * PI / (TURN//2)
        negative_square = -x*x
        c = cosine = Decimal(1)
        s = sine = x
        for j in range(2, 102, 2):
            c *= negative_square / ((j-1)*j)
            s *= negative_square / (j*(j+1))
            cosine += c
            sine += s
        return cosine * 16384, sine * 16384


def stages(phase):
    """Yield the state just after acceptance, then each of 16 rotation edges."""
    quadrant, remainder = divmod(phase % TURN, TURN//4)
    x, y = ((INITIAL, 0), (0, INITIAL), (-INITIAL, 0), (0, -INITIAL))[quadrant]
    z = remainder * 256
    yield x, y, z
    for i, angle in enumerate(ANGLES):
        direction = 1 if z >= 0 else -1
        x, y = x - direction * (y // (1 << i)), y + direction * (x // (1 << i))
        z -= direction * angle
        if not (-2**21 <= x < 2**21 and -2**21 <= y < 2**21 and -2**23 <= z < 2**23):
            raise ValueError(f"overflow at phase {phase}, step {i}")
        yield x, y, z


def errors(phases):
    """Validate outputs before using the integer model for cycle equivalence."""
    worst = {}
    for phase in phases:
        x, y, _ = tuple(stages(phase))[-1]
        for pin, value, expected in zip(("cosine", "sine"), (x//64, y//64), real_outputs(phase)):
            error = abs(expected - value)
            if error > LIMIT:
                raise ValueError(f"{pin} phase={phase} error={error} LSB")
            if pin not in worst or worst[pin][0] < error:
                worst[pin] = error, phase
    return {pin: dict(lsb=f"{error:.9f}", phase=p) for pin, (error, p) in worst.items()}


def pins(step=STEPS, xyz=(0, 0, 0), valid=False):
    x, y, z = xyz
    return dict(ready_in=int(step == STEPS), valid_out=int(valid),
                cosine=(x//64) % TURN if valid else 0, sine=(y//64) % TURN if valid else 0,
                dbg_step=step, dbg_x=x % (1 << 22), dbg_y=y % (1 << 22), dbg_z=z % (1 << 24))


def suite():
    rng = Random(SEED)
    # Axis and octant boundaries, including the negative side of zero.
    phases = [(p+offset) % TURN for p in range(0, TURN, TURN//8)
              for offset in (0, -1, 1, -2, 2)] + rng.sample(range(TURN), 256)
    checked = phases + [0xabc1, 0xffff]
    accuracy = errors(checked)
    rows = []

    def edge(rst, valid, phase, result):
        before = rows[-1][1] if rows else dict.fromkeys(OUTPUTS, 0)
        rows.append((dict(rst=rst, valid_in=valid, phase=phase), result, before))

    edge(1, 1, 65535, pins())
    for n, phase in enumerate(phases):
        # Hold a pending request through all 16 busy edges on alternate runs.
        pending = n % 2 == 0 and n+1 < len(phases)
        for i, xyz in enumerate(stages(phase)):
            valid = int(i == 0 or pending)
            angle = phase if not i else phases[n+1] if pending else rng.randrange(TURN)
            edge(0, valid, angle, pins(i, xyz, i == STEPS))
        if not pending:
            edge(0, 0, 0, pins(xyz=xyz))

    for last in (0, 7, 15, 16):
        for i, xyz in enumerate(stages(0xabc1)):
            edge(0, int(i == 0), 0xabc1, pins(i, xyz, i == STEPS))
            if i == last:
                break
        edge(1, 1, 0x1111, pins())
    for i, xyz in enumerate(stages(0xffff)):
        edge(0, int(i == 0), 0xffff, pins(i, xyz, i == STEPS))
    edge(0, 0, 0, pins(xyz=xyz))
    return rows, dict(iterations=STEPS, reciprocal_gain=INITIAL, angles=list(ANGLES),
                      limit_lsb=LIMIT, max_error=accuracy, distinct_phases=len(set(checked)),
                      accepted=sum(not p["rst"] and p["valid_in"] and old["ready_in"]
                                   for p, _, old in rows),
                      completions=sum(y["valid_out"] for _, y, _ in rows),
                      resets=sum(p["rst"] for p, _, _ in rows))


FAULTS = {
    "reverse": ("Cordic.xdl", "negative ? y -% sx.shifted : y +% sx.shifted",
                "negative ? y +% sx.shifted : y -% sx.shifted",
                (3, "after", "dbg_y", 636751, 3557553)),
    "skip": ("Cordic.xdl", "idle ? index : index +% 1", "idle ? index : index == 6 ? 8 : index +% 1",
             (9, "after", "dbg_step", 7, 8)),
    "quadrant": ("Cordic.xdl", "quadrant == 3 ? opposite", "quadrant == 3 ? radius",
                 (19, "after", "dbg_y", 3557553, 636751)),
    "logical": ("CordicShift.xdl", "bit_at(value, 21)", "bit_at(value, 21) & 0",
                (7, "after", "dbg_x", 1047779, 785635)),
    "early": ("Cordic.xdl", "next done = index == 15", "next done = index == 14",
              (17, "after", "valid_out", 0, 1)),
    "gain": ("Cordic.xdl", "zero | 636751", "zero | 1048576",
             (2, "after", "dbg_x", 636751, 1048576)),
}


if __name__ == "__main__":
    print(errors(range(TURN)))
