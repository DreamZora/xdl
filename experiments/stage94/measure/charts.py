"""Render the README figures from the archived MAC and HX8K runs."""
import csv
import json
from pathlib import Path
from statistics import median
import sys
from xml.sax.saxutils import escape


def mac(path):
    with path.open() as stream:
        rows = [r for r in csv.DictReader(stream) if r["phase"] == "params" and r["key"] == "mac1"]
    for key, name, mode in (("xdl-v1", "XDL", "V1"), ("spinal", "SpinalHDL", "JVM"),
                            ("chisel", "Chisel", "JVM"), ("xdl", "XDL", "CLI"),
                            ("veryl", "Veryl", "CLI")):
        sample = [r for r in rows if r["lang"] == key]
        if sorted(int(r["round"]) for r in sample) != list(range(101)):
            raise ValueError(f"Incomplete or duplicate {key} timings")
        times = [median(int(r[k]) for r in sample) / 1000 for k in ("generate_us", "checked_us")]
        yield name, mode, *times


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


def chart(path, title, caption, columns, data, *, separate_cli=False):
    rows = list(data)
    desc = "; ".join(f"{(name + ' ' + mode).strip()}: {left}, {right}"
                     for name, mode, left, right in rows)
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
        for value, y in zip(values, positions):
            if not 0 <= value <= limit:
                raise ValueError(f"Out of scale: {value} {unit}")
            best = value == min(values)
            color = "#b3fc69" if best else "#63d8f3"
            width = 200 * value / limit
            style = "value best" if best else "value"
            svg.append(f'''  <g transform="translate({x} {y})">
    <g class="bars">
      <rect y="-7" width="200" height="14" fill="#263a52" rx="3"/>
      <rect y="-7" width="{width:.2f}" height="14" fill="{color}" rx="2"/>
    </g>
    <text class="{style}" x="298" y="7">{value:.{digits}f}</text>
  </g>''')
    path.write_text("\n".join(svg) + "\n</svg>\n")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    chart(root / "mac.svg", "9-bit MAC: median time to SV and to 256 checked steps (ms)",
          "9-bit MAC", [("SV", "ms", 24, 3), ("SV + Icarus", "ms", 24, 3)],
          mac(root / "warm.csv"), separate_cli=True)
    chart(root / "arbiter.svg", "Five-way arbiter: logic cells and worst internal setup path (ns)",
          "HX8K", [("Area", "LC", 50, 0), ("Setup", "ns", 12, 3)],
          arbiters(root / "stream.json", root.parent / "stage-94" / "baseline.json"))
