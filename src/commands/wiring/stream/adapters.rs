//! Ordinary XDL instead of rewriting a user design. The named components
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
    let header = |body: String, batch: bool, imported: bool| {
        let clocks = if dual {
            format!("in {tx}: clock, in {rx}: clock")
        } else {
            format!("in {tx}: clock")
        };
        let (reset, from_domain, to_domain, domains, block) = if s.mode == "sync" {
            (
                "bit",
                "",
                "",
                String::new(),
                format!("rising({tx}) reset high({rst})"),
            )
        } else {
            let mut domains =
                format!("    domain tx = rising({tx}) reset async_sync high({rst})\n");
            if dual {
                domains.push_str(&format!(
                    "    domain rx = rising({rx}) reset async_sync high({rst})\n"
                ));
            }
            (
                "reset",
                " @tx",
                if dual { " @rx" } else { " @tx" },
                domains,
                "tx".to_owned(),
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
    sink {a}: InputLink{from_domain}, source {b}: OutputLink{to_domain}
) {{
{group}    interface InputLink {{ out data: uint[{w}], out valid: bit, in ready: bit }}
    interface OutputLink {{ out data: uint[{v}], out valid: bit, in ready: bit }}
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
            let wrap = |call: String| {
                header(
                    format!(
                        "        inst stage_path = {call}
        connect {a} -> stage_path.src
        connect stage_path.dst -> {b}"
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
    let bridge = |ty: &str, extra: &str| {
        format!(
            "        inst bridge = stream.crossing[T = {ty}, D = {depth}](
            clk_src = {tx}, clk_dst = {rx}, rst = {rst}{extra})"
        )
    };
    let gather = |extra: &str| {
        format!(
        "        inst packer = stream.gather[T = uint[{w}], N = {ratio}](clk = {tx}, rst = {rst}{extra})"
    )
    };
    let scatter = |extra: &str| {
        format!(
        "        inst unpacker = stream.scatter[T = uint[{v}], N = {ratio}](clk = {rx}, rst = {rst}{extra})"
    )
    };
    let (name, body, batch) = match (dual, w.cmp(&v)) {
        (true, std::cmp::Ordering::Equal) => {
            let channel = bridge(&format!("uint[{w}]"), "");
            (
                "crossing",
                format!(
                    "{channel}
        connect {a} -> bridge.src
    }}
    sync rx {{
        connect bridge.dst -> {b}"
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
        connect {a} -> packer.src
        drive {b}.valid = packer.dst.valid
        drive {b}.data = pack(packer.dst.data)"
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
        connect unpacker.dst -> {b}
        drive {a}.ready = unpacker.src.ready"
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
        connect {a} -> packer.src
        connect packer.dst -> bridge.src
    }}
    sync rx {{
        drive {b}.valid = bridge.dst.valid
        drive {b}.data = pack(bridge.dst.data)"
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
        drive {a}.ready = bridge.src.ready
    }}
    sync rx {{
{split}
        connect bridge.dst -> unpacker.src
        connect unpacker.dst -> {b}"
                ),
                true,
            )
        }
    };
    Ok(vec![(name, header(body, batch, true))])
}
