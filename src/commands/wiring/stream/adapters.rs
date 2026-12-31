//! Ordinary Xumi instead of rewriting a user design. The named components
//! are imported through the same explicit root as a handwritten caller.
use super::Stream;

pub(super) fn recipes(s: &Stream, top: &str) -> Result<Vec<(&'static str, String)>, String> {
    let a = &s.from.port;
    let b = &s.to.port;
    let tx = &s.from.clock;
    let rx = &s.to.clock;
    let rst = &s.reset;
    let w = s.from.width;
    let v = s.to.width;
    let cap = s.capacity;
    let dual = tx != rx;
    let ratio = w.max(v) / w.min(v);
    // Preserve user pin names when an endpoint is itself called tx, rx,
    // bridge or one of the other implementation names.
    let fresh = |base: &str| {
        let mut name = base.to_owned();
        while [a, b, tx, rx, rst].contains(&&name) {
            name.push('_');
        }
        name
    };
    let (source, sink) = (fresh("tx"), fresh("rx"));
    let (input, output) = (fresh("InputLink"), fresh("OutputLink"));
    let header = |body: String, batch: bool, imported: bool| {
        let clocks = if dual {
            format!("in {tx}: clock, in {rx}: clock")
        } else {
            format!("in {tx}: clock")
        };
        let (reset, from_domain, to_domain, domains, block) = if s.mode == "sync" {
            (
                "bit",
                String::new(),
                String::new(),
                String::new(),
                format!("rising({tx}) reset high({rst})"),
            )
        } else {
            let mut domains =
                format!("    domain {source} = rising({tx}) reset async_sync high({rst})\n");
            if dual {
                domains.push_str(&format!(
                    "    domain {sink} = rising({rx}) reset async_sync high({rst})\n"
                ));
            }
            (
                "reset",
                format!(" @{source}"),
                format!(" @{}", if dual { &sink } else { &source }),
                domains,
                source.clone(),
            )
        };
        let group = if batch {
            format!("    array Batch[{ratio}]: uint[{}]\n", w.min(v))
        } else {
            String::new()
        };
        let import = if imported {
            "import std.stream\n\n"
        } else {
            ""
        };
        format!(
            "{import}module {top}(
    {clocks}, in {rst}: {reset},
    sink {a}: {input}{from_domain}, source {b}: {output}{to_domain}
) {{
{group}    interface {input} {{ out data: uint[{w}], out valid: bit, in ready: bit }}
    interface {output} {{ out data: uint[{v}], out valid: bit, in ready: bit }}
{domains}    sync {block} {{
{body}
    }}
}}
"
        )
    };
    if !dual && w == v {
        let mut recipes = Vec::new();
        if cap == 0 && s.latency[0] == 0 {
            recipes.push((
                "direct",
                header(format!("        connect {a} -> {b}"), false, false),
            ));
        }
        if s.mode == "sync" && s.latency[1] > 0 {
            let n = cap.max(s.latency[0]).max(1);
            let depth = cap.max(1);
            let stage = fresh("stage_path");
            let wrap = |call: String| {
                header(
                    format!(
                        "        inst {stage} = {call}
        connect {a} -> {stage}.src
        connect {stage}.dst -> {b}"
                    ),
                    false,
                    true,
                )
            };
            recipes.push((
                "pipeline",
                wrap(format!(
                    "stream.pipeline[T = uint[{w}], N = {n}](clk = {tx}, rst = {rst}, stop = 0)"
                )),
            ));
            recipes.push((
                "fifo",
                wrap(format!(
                    "stream.fifo[T = uint[{w}], D = {depth}](clk = {tx}, rst = {rst})"
                )),
            ));
            // If neither a single FIFO nor pure pipeline can cover both
            // bounds, combine a depth-D queue with L-1 elastic registers.
            if s.latency[0] > 1 && s.latency[1] < cap {
                let queue = fresh("queue");
                let extra = s.latency[0] - 1;
                let slots = cap - extra;
                recipes.push(("fifo_pipeline",header(format!(
                    "        inst {queue} = stream.fifo[T = uint[{w}], D = {slots}](clk = {tx}, rst = {rst})
        inst {stage} = stream.pipeline[T = uint[{w}], N = {extra}](clk = {tx}, rst = {rst}, stop = 0)
        connect {a} -> {queue}.src
        connect {queue}.dst -> {stage}.src
        connect {stage}.dst -> {b}"),false,true)));
            }
        }
        return if recipes.is_empty() {
            Err("no same-clock recipe for these reset, latency and capacity requirements".into())
        } else {
            Ok(recipes)
        };
    }
    if s.mode != "async_sync" {
        return Err("grouping and crossing require async_sync reset at both ends".into());
    }
    // Size the crossing for whole groups, with a separate holding
    // register for the partial group in the width converter.
    let depth = cap.div_ceil(s.group()).max(2).next_power_of_two();
    let crossing = fresh("bridge");
    let packer = fresh("packer");
    let unpacker = fresh("unpacker");
    let bridge = |ty: &str, extra: &str| {
        format!(
            "        inst {crossing} = stream.crossing[T = {ty}, D = {depth}](
            clk_src = {tx}, clk_dst = {rx}, rst = {rst}{extra})"
        )
    };
    let gather = |extra: &str| {
        format!(
        "        inst {packer} = stream.gather[T = uint[{w}], N = {ratio}](clk = {tx}, rst = {rst}{extra})"
    )
    };
    let scatter = |extra: &str| {
        format!(
        "        inst {unpacker} = stream.scatter[T = uint[{v}], N = {ratio}](clk = {rx}, rst = {rst}{extra})"
    )
    };
    let (name, body, batch) = match (dual, w.cmp(&v)) {
        (true, std::cmp::Ordering::Equal) => {
            let channel = bridge(&format!("uint[{w}]"), "");
            (
                "crossing",
                format!(
                    "{channel}
        connect {a} -> {crossing}.src
    }}
    sync {sink} {{
        connect {crossing}.dst -> {b}"
                ),
                false,
            )
        }
        (false, std::cmp::Ordering::Equal) => unreachable!(),
        (false, std::cmp::Ordering::Less) => {
            let group = gather(&format!(", dst.ready = {b}.ready"));
            (
                "gather",
                format!(
                    "{group}
        connect {a} -> {packer}.src
        drive {b}.valid = {packer}.dst.valid
        drive {b}.data = pack({packer}.dst.data)"
                ),
                false,
            )
        }
        (false, std::cmp::Ordering::Greater) => {
            let split = scatter(&format!(
                ",\n            src.data = Batch({a}.data), src.valid = {a}.valid"
            ));
            (
                "scatter",
                format!(
                    "{split}
        connect {unpacker}.dst -> {b}
        drive {a}.ready = {unpacker}.src.ready"
                ),
                true,
            )
        }
        (true, std::cmp::Ordering::Less) => {
            let group = gather("");
            let channel = bridge("Batch", &format!(", dst.ready = {b}.ready"));
            (
                "gather_crossing",
                format!(
                    "{group}
{channel}
        connect {a} -> {packer}.src
        connect {packer}.dst -> {crossing}.src
    }}
    sync {sink} {{
        drive {b}.valid = {crossing}.dst.valid
        drive {b}.data = pack({crossing}.dst.data)"
                ),
                true,
            )
        }
        (true, std::cmp::Ordering::Greater) => {
            let channel = bridge(
                "Batch",
                &format!(", src.data = Batch({a}.data), src.valid = {a}.valid"),
            );
            let split = scatter("");
            (
                "crossing_scatter",
                format!(
                    "{channel}
        drive {a}.ready = {crossing}.src.ready
    }}
    sync {sink} {{
{split}
        connect {crossing}.dst -> {unpacker}.src
        connect {unpacker}.dst -> {b}"
                ),
                true,
            )
        }
    };
    Ok(vec![(name, header(body, batch, true))])
}
