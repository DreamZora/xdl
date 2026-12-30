"""Render the README figures from the archived MAC and HX8K runs."""
import csv
import json
from math import log10
from pathlib import Path
from statistics import median
import sys
from xml.sax.saxutils import escape


LANES = (("xdl-v1", "XDL", "V1"), ("spinal", "SpinalHDL", "JVM"),
         ("chisel", "Chisel", "JVM"), ("xdl", "XDL", "CLI"),
         ("veryl", "Veryl", "CLI"))


def timings(path):
    with path.open() as stream:
        return [r for r in csv.DictReader(stream) if r["key"] == "mac1"]


def samples(rows, key, phase, count):
    group = [r for r in rows if r["lang"] == key and r["phase"] == phase]
    if sorted(int(r["round"]) for r in group) != list(range(count)):
        raise ValueError(f"Incomplete or duplicate {key} {phase} timings")
    return group


def cold(rows):
    for key, name in (("xdl", "XDL"), ("veryl", "Veryl"),
                      ("spinal", "SpinalHDL"), ("chisel", "Chisel")):
        builds = samples(rows, key, "initial", 7)
        diagnostics = samples(rows, key, "bad", 7)
        yield (name, "", median(int(r["checked_us"]) for r in builds) / 1000,
               median(int(r["generate_us"]) for r in diagnostics) / 1000)


def warm(rows):
    edits, startup = [], []
    for key, name, mode in LANES:
        group = samples(rows, key, "params", 101)
        sv = median(int(r["generate_us"]) for r in group) / 1000
        total = median(int(r["checked_us"]) for r in group) / 1000
        edits.append((name, mode, sv, total))
        # CLI warmups start new processes, not requests to a resident server.
        first = None
        if mode != "CLI":
            request, = samples(rows, key, "first", 1)
            first = int(request["checked_us"]) / 1000
        peak = max(int(r["generation_peak_kib"]) for r in group) / 1024
        startup.append((name, mode, first, peak))
    return edits, startup


def arbiters(path, baseline):
    library = json.loads(path.read_text())["arb1"]
    frozen = json.loads(baseline.read_text())
    for name, kind, record in (
        ("XDL", "std", library),
        ("XDL", "base", frozen["xdl"]["arb1"]),
        ("Chisel", "", frozen["chisel"]["arb1"]),
        ("Veryl", "", frozen["veryl"]["arb1"]),
        ("SpinalHDL", "", frozen["spinal"]["arb1"]),
    ):
        routes = record["device"]["routes"]
        cells, = {routes[k]["logic_cells"] for k in ("1", "7", "41")}
        paths = []
        for seed in ("1", "7", "41"):
            clock, = routes[seed]["clocks"].values()
            paths.append(clock["period_ns"])
        yield name, kind, cells, max(paths)


def chart(path, title, caption, columns, data, *, separate_cli=False, log_scale=False):
    rows = list(data)
    descriptions = []
    for name, mode, *values in rows:
        labels = ["n/a" if value is None else str(round(value, digits))
                  for value, (_, _, _, digits) in zip(values, columns, strict=True)]
        descriptions.append(f"{(name + ' ' + mode).strip()}: {', '.join(labels)}")
    desc = "; ".join(descriptions)
    positions = [90 + 51 * i + (10 if separate_cli and i >= 3 else 0) for i in range(len(rows))]
    svg = [f'''<svg xmlns="http://www.w3.org/2000/svg" width="920" height="340" viewBox="0 0 920 340" role="img" aria-labelledby="title desc">
  <title id="title">{escape(title)}</title>
  <desc id="desc">{escape(desc)}</desc>
  <style>
    text {{ font: 600 22px -apple-system, "Segoe UI", Arial, sans-serif; fill: #ecf3fc }}
    .mode {{ font: 17px "Liberation Mono", monospace; fill: #aabfd8; text-anchor: end }}
    .value {{ font: bold 22px "Liberation Mono", monospace; text-anchor: end }}
    .best {{ fill: #b3fc69 }}
    .unit {{ fill: #aabfd8; font-size: 18px; font-weight: 400 }}
    @media (max-width: 620px) {{
      text {{ font-size: 29px }}
      .unit, .mode {{ font-size: 24px }}
      .mode {{ transform: translateX(32px) }}
      .value {{ font-size: 31px }}
      .bars {{ transform: translateX(24px) scaleX(.74) }}
      .heading {{ transform: translateX(24px) }}
    }}
  </style>
  <rect width="920" height="340" rx="14" fill="#101b2c"/>
  <path d="M30 38h9V24h14v14h14V24h9" stroke="#63d8f3" stroke-width="3" fill="none"/>
  <text x="90" y="39">{caption}</text>
  <path d="M30 61h860M566 19v300" stroke="#344960"/>''']
    if log_scale:
        svg.append('''  <style>
    .axis { font: 17px "Liberation Mono", monospace; fill: #aabfd8; text-anchor: middle }
    @media (max-width: 620px) {
      .axis { font-size: 21px }
      .value { font-size: 26px }
    }
  </style>''')
    if separate_cli:
        svg.append('  <path d="M30 218h860" stroke="#425770" stroke-dasharray="4 5"/>')
    for (name, mode, *_), y in zip(rows, positions):
        svg.append(f'  <g transform="translate(0 {y})">')
        svg.append(f'    <text x="30" y="7">{name}</text>')
        if mode:
            svg.append(f'    <text class="mode" x="208" y="6">{mode}</text>')
        svg.append('  </g>')
    for j, (label, unit, limit, digits) in enumerate(columns):
        x = 240 + 350 * j
        svg.append(f'  <text class="heading" x="{x}" y="39">{label}<tspan class="unit" dx="9">({unit})</tspan></text>')
        values = [r[j + 2] for r in rows]
        minimum = min(v for v in values if v is not None)
        if log_scale:
            # A zero-based bar would make the shortest cold timings subpixel.
            for k, tick in enumerate(("1", "10", "100", "1k", "10k")):
                pos = x + k * 40
                svg.append(f'  <path d="M{pos} 70V270" stroke="#344960"/>')
                svg.append(f'  <text class="axis" x="{pos}" y="302">{tick}</text>')
        for value, y in zip(values, positions):
            if value is None:
                svg.append(f'  <text class="value" x="{x+298}" y="{y+7}">—</text>')
                continue
            if not 0 <= value <= limit:
                raise ValueError(f"Out of scale: {value} {unit}")
            best = value == minimum
            color = "#b3fc69" if best else "#63d8f3"
            style = "value best" if best else "value"
            svg.append(f'  <g transform="translate({x} {y})">')
            if log_scale:
                if value < 1:
                    raise ValueError(f"Below log scale: {value} {unit}")
                offset = 40 * log10(value)
                svg.append('    <path d="M0 0H160" stroke="#476281" stroke-width="2"/>')
                svg.append(f'    <circle cx="{offset:.2f}" r="8" fill="{color}"/>')
            else:
                width = 200 * value / limit
                svg.append(f'''    <g class="bars">
      <rect y="-7" width="200" height="14" fill="#263a52" rx="3"/>
      <rect y="-7" width="{width:.2f}" height="14" fill="{color}" rx="2"/>
    </g>''')
            svg.append(f'    <text class="{style}" x="298" y="7">{value:.{digits}f}</text>')
            svg.append('  </g>')
    path.write_text("\n".join(svg) + "\n</svg>\n")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    edits, startup = warm(timings(root / "warm.csv"))
    chart(root / "mac.svg", "9-bit MAC: median time to SV and to 256 checked steps (ms)",
          "9-bit MAC", [("SV", "ms", 24, 3), ("SV + Icarus", "ms", 24, 3)],
          edits, separate_cli=True)
    chart(root / "cold.svg", "Cold build through verification and first diagnostic: medians in ms, log scale",
          "Cold", [("Build + test", "ms", 10000, 3), ("Diagnostic", "ms", 10000, 3)],
          cold(timings(root / "edits.csv")), log_scale=True)
    chart(root / "session.svg", "First verified resident request (ms) and peak RSS during warm SV generation (MiB)",
          "9-bit MAC", [("First request", "ms", 600, 3), ("Peak RSS", "MiB", 200, 2)],
          startup, separate_cli=True)
    chart(root / "arbiter.svg", "Five-way arbiter: logic cells and worst internal setup path (ns)",
          "HX8K", [("Area", "LC", 50, 0), ("Setup", "ns", 12, 3)],
          arbiters(root / "stream.json", root.parent / "stage-94" / "baseline.json"))
