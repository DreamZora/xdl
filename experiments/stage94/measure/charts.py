"""Render the README figures from the archived four-HDL comparison."""
import csv
import json
from math import log10
from pathlib import Path
from statistics import median
import sys
from xml.sax.saxutils import escape


# Historical CSV and JSON keys keep the tool name used at measurement time.
LANES = (("xdl-v1", "Xumi", "V1"), ("spinal", "SpinalHDL", "JVM"),
         ("chisel", "Chisel", "JVM"), ("xdl", "Xumi", "CLI"),
         ("veryl", "Veryl", "CLI"))


def timings(path, case="mac1"):
    with path.open() as stream:
        return [r for r in csv.DictReader(stream) if r["key"] == case]


def samples(rows, key, phase, count):
    group = [r for r in rows if r["lang"] == key and r["phase"] == phase]
    if sorted(int(r["round"]) for r in group) != list(range(count)):
        raise ValueError(f"Incomplete or duplicate {key} {phase} timings")
    return group


def cold_chart(path, rows):
    """Five cold-build scenarios on a shared logarithmic time scale."""
    operations = (("initial", "Build"), ("leaf", "Swap"), ("port", "Rename"),
                  ("bad", "Diagnostic"), ("restore", "Restore"))
    languages = (("xdl", "Xumi"), ("veryl", "Veryl"), ("spinal", "SpinalHDL"), ("chisel", "Chisel"))
    times = []
    for phase, _ in operations:
        field = "generate_us" if phase == "bad" else "checked_us"
        times.append([median(int(r[field]) for r in samples(rows, key, phase, 7)) / 1000
                      for key, _ in languages])
    desc = "; ".join(label + ": " + ", ".join(f"{v:.3f}" for v in values)
                     for (_, label), values in zip(operations, times))
    svg = [f'''<svg xmlns="http://www.w3.org/2000/svg" width="920" height="390" viewBox="0 0 920 390" role="img" aria-labelledby="title desc">
  <title id="title">Cold edits: median milliseconds for Xumi, Veryl, SpinalHDL and Chisel (log scale)</title>
  <desc id="desc">{desc}</desc>
  <style>
    text {{ font: 600 22px -apple-system, "Segoe UI", Arial, sans-serif; text-anchor: middle; fill: #ecf3fc }}
    .label {{ text-anchor: start }}
    .value {{ font: bold 22px "Liberation Mono", monospace }}
    .axis {{ font: 15px "Liberation Mono", monospace; fill: #aabfd8 }}
    @media (max-width: 620px) {{
      text, .value {{ font-size: 28px }}
      .axis {{ font-size: 19px }}
      .label {{ font-size: 26px }}
    }}
  </style>
  <rect width="920" height="390" rx="14" fill="#101b2c"/>
  <text class="label" x="26" y="39">Cold (ms)</text>
  <path d="M26 61H894M177 16V372" stroke="#344960"/>''']
    for i, (_, label) in enumerate(operations):
        svg.append(f'  <text class="label" x="26" y="{100 + i * 56}">{label}</text>')
    for j, (_, name) in enumerate(languages):
        svg.append(f'  <g transform="translate({274 + 178 * j} 0)">')
        svg.append(f'    <text y="39">{name}</text>')
        for k, tick in enumerate(("1", "10", "100", "1k", "10k")):
            x = (k - 2) * 36
            svg.append(f'    <text class="axis" x="{x}" y="367">{tick}</text>')
        for i, values in enumerate(times):
            value = values[j]
            if not 1 <= value <= 10000:
                raise ValueError(f"Outside log scale: {value} ms")
            x = (log10(value) - 2) * 36
            color = "#b3fc69" if value == min(values) else "#63d8f3"
            svg.append(f'''    <g transform="translate(0 {108 + i * 56})">
      <text class="value" y="-12">{value:.3f}</text>
      <path d="M-72 0H72M-72 -4v8M-36 -4v8M0 -4v8M36 -4v8M72 -4v8" stroke="#496781" stroke-width="2"/>
      <circle cx="{x:.2f}" r="6" fill="{color}"/>
    </g>''')
        svg.append('  </g>')
    path.write_text("\n".join(svg) + "\n</svg>\n")


def workloads(mac_rows, recorder_path):
    with recorder_path.open() as stream:
        recorder = [r for r in csv.DictReader(stream) if r["bits"] == "6" and r["round"] != "0"]
    for key, name, mode in LANES:
        mac = samples(mac_rows, key, "params", 101)
        dual = [r for r in recorder if r["lane"] == key]
        if sorted(int(r["round"]) for r in dual) != list(range(1, 12)):
            raise ValueError(f"Incomplete or duplicate {key} recorder timings")
        yield (name, mode, median(int(r["checked_us"]) for r in mac) / 1000,
               median(int(r["checked_us"]) for r in dual) / 1000)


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
        ("Xumi", "std", library),
        ("Xumi", "base", frozen["xdl"]["arb1"]),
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
            width = 200 * value / limit
            svg.append(f'''    <g class="bars">
      <rect y="-7" width="200" height="14" fill="#263a52" rx="3"/>
      <rect y="-7" width="{width:.2f}" height="14" fill="{color}" rx="2"/>
    </g>''')
            svg.append(f'    <text class="{style}" x="298" y="7">{value:.{digits}f}</text>')
            svg.append('  </g>')
    path.write_text("\n".join(svg) + "\n</svg>\n")


def detection_chart(path, recorder, *, title, before, errors, replay, mismatch):
    """Group the four faulty recorder variants by the first observable failure."""
    early, late = {}, []
    differences = set()
    for key, name in (("xdl", "Xumi"), ("spinal", "SpinalHDL"),
                      ("chisel", "Chisel"), ("veryl", "Veryl")):
        fault = recorder[key]["after"]["omit"]
        if fault["rejected"]:
            early[name] = fault["diagnostic"]
        else:
            late.append(name)
            differences.add(tuple(fault["first"]))

    # The labels name the two diagnostics in order and share a single replay step.
    if (not early.get("Xumi", "").startswith("E_FIELD: missing field Item.last")
            or not early.get("SpinalHDL", "").startswith("UNASSIGNED REGISTER")
            or len(late) != 2 or len(differences) != 1):
        raise ValueError("Recorder results changed; review the detection chart and README captions")
    (step, phase, signal, expected, actual), = differences
    if (phase, signal) != ("post", "last"):
        raise ValueError(differences)
    replay = replay.format(step=step)
    mismatch = mismatch.format(expected=expected, actual=actual)
    early_names = " · ".join(early)
    late_names = " · ".join(late)
    path.write_text(f'''<svg xmlns="http://www.w3.org/2000/svg" width="920" height="242" viewBox="0 0 920 242" role="img" aria-labelledby="title desc">
  <title id="title">{title}</title>
  <desc id="desc">{early_names}: {before}. {late_names}: {replay}. {mismatch}.</desc>
  <style>
    text {{ font: 600 29px -apple-system, "Segoe UI", Arial, sans-serif; text-anchor: middle; fill: #ecf3fc }}
    .stage {{ font-size: 35px; font-weight: 700; fill: currentColor }}
    .detail {{ font-size: 22px; font-weight: 400; fill: #c0d2e8 }}
    @media (max-width: 620px) {{
      text {{ font-size: 34px }}
      .stage {{ font-size: 39px }}
      .detail {{ font-size: 25px }}
    }}
  </style>
  <rect width="920" height="242" rx="14" fill="#101b2c"/>
  <path d="M40 98H880m-12 -9 12 9-12 9" fill="none" stroke="#607690" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
  <g transform="translate(230 0)" color="#b3fc69">
    <text y="56">{early_names}</text>
    <circle cy="98" r="22" fill="#101b2c" stroke="currentColor" stroke-width="3"/>
    <rect x="-8" y="90" width="16" height="16" rx="2" fill="currentColor"/>
    <text class="stage" y="169">{before}</text>
    <text class="detail" y="211">{errors}</text>
  </g>
  <g transform="translate(690 0)" color="#ffc16b">
    <text y="56">{late_names}</text>
    <circle cy="98" r="22" fill="#101b2c" stroke="currentColor" stroke-width="3"/>
    <path d="M-13 104h7V92H6v12h7" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linejoin="round"/>
    <text class="stage" y="169">{replay}</text>
    <text class="detail" y="211">{mismatch}</text>
  </g>
</svg>
''')


if __name__ == "__main__":
    root = Path(sys.argv[1])
    edits, startup = warm(timings(root / "warm.csv"))
    chart(root / "xumi-mac.svg", "9-bit MAC: median time to SV and to 256 checked steps (ms)",
          "9-bit MAC", [("SV", "ms", 24, 3), ("SV + Icarus", "ms", 24, 3)],
          edits, separate_cli=True)
    cold_chart(root / "xumi-cold.svg", timings(root / "edits.csv"))
    chart(root / "xumi-workloads.svg", "Median time to verified output: 5-bit MAC and dual-clock recorder (ms)",
          "Replay", [("5-bit MAC", "ms", 60, 3), ("Dual clock", "ms", 60, 3)],
          workloads(timings(root / "warm.csv", "mac0"), root / "recorder.csv"), separate_cli=True)
    chart(root / "xumi-session.svg", "First verified resident request (ms) and peak RSS during warm SV generation (MiB)",
          "9-bit MAC", [("First request", "ms", 600, 3), ("Peak RSS", "MiB", 200, 2)],
          startup, separate_cli=True)
    chart(root / "xumi-arbiter.svg", "Five-way arbiter: logic cells and worst internal setup path (ns)",
          "HX8K", [("Area", "LC", 50, 0), ("Setup", "ns", 12, 3)],
          arbiters(root / "stream.json", root.parent / "stage-94" / "baseline.json"))

    recorder = json.loads((root / "dual-clock.json").read_text())
    detection_chart(root / "xumi-language.svg", recorder, title="漏接 last：何时发现？",
                    before="生成 RTL 前", errors="字段缺失 · 寄存器未赋值",
                    replay="仿真第 {step} 步", mismatch="last 应为 {expected}，实际为 {actual}")
    detection_chart(root / "xumi-language.zh-TW.svg", recorder, title="漏接 last：何時發現？",
                    before="產生 RTL 前", errors="缺少欄位 · 暫存器未賦值",
                    replay="模擬第 {step} 步", mismatch="last 應為 {expected}，實際為 {actual}")
    detection_chart(root / "xumi-language.en.svg", recorder, title="When was the missing last field caught?",
                    before="Before RTL output", errors="Missing field · Unassigned register",
                    replay="Simulation step {step}", mismatch="last: expected {expected}, got {actual}")
