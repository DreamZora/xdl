//! A generated clock exists only when a real divider drives the DUT port.
use super::*;

pub(super) fn build(
    work: &Path,
    module: &Value,
    intent: &Intent,
    r: &inputs::Register,
) -> Result<()> {
    let ports = object(&module["ports"])?;
    let generated = intent.spec["kind"] == "generated";
    let target = string(&intent.spec["target"])?;
    let source = string(&intent.spec["source"])?;
    ensure!(
        intent.top != "XumiClockBoard" && !ports.contains_key("dut"),
        "E_BOARD: name conflict"
    );
    let mut external = Vec::new();
    let mut lines = Vec::new();
    let mut connections = Vec::new();
    for (key, port) in ports {
        connections.push(format!(".{key}({key})"));
        if generated && key == target {
            continue;
        }
        external.push(key.as_str());
        let width = array(&port["bits"])?.len();
        let shape = if width > 1 {
            format!("[{}:0] ", width - 1)
        } else {
            String::new()
        };
        lines.push(format!("{} {shape}{key};", string(&port["direction"])?));
    }
    if generated {
        ensure!(
            ["feedback", "divider", "xumi_feedback", "xumi_div_reset_n"]
                .iter()
                .all(|key| !ports.contains_key(*key)),
            "E_BOARD: divider name conflict"
        );
        let inv = r
            .inverter
            .as_ref()
            .ok_or("E_BOARD: expected explicit inverter")?;
        ensure!(
            r.inactive.len() == 1,
            "E_BOARD: expected one low-active reset"
        );
        let reset = r
            .inactive
            .iter()
            .find(|(_, level)| *level == "1")
            .ok_or("E_BOARD: expected low-active reset")?
            .0;
        external.push("xumi_div_reset_n");
        lines.push("input xumi_div_reset_n;".into());
        lines.push(format!("wire {target}, xumi_feedback;"));
        lines.push(format!(
            "{} feedback(.{}({target}), .{}(xumi_feedback));",
            inv.cell, inv.input, inv.output
        ));
        lines.push(format!("{} divider(.{}({source}), .{reset}(xumi_div_reset_n), .{}(xumi_feedback), .{}({target}));",
            r.cell,r.clock,r.data,r.output));
    }
    let rtl = format!(
        "module XumiClockBoard({});\n  {}\n  {} dut({});\nendmodule\n",
        external.join(", "),
        lines.join("\n  "),
        intent.top,
        connections.join(", ")
    );
    fs::write(work.join("board.v"), rtl).map_err(io)
}

pub(super) fn verify(work: &Path, intent: &Intent, r: &inputs::Register) -> Result<()> {
    let board = json_file(&work.join("board.json"))?;
    let board = &board["modules"]["XumiClockBoard"];
    let cells = &board["cells"];
    let external = &board["ports"];
    let pins = &cells["dut"]["connections"];
    let generated = intent.spec["kind"] == "generated";
    let target = string(&intent.spec["target"])?;
    let source = string(&intent.spec["source"])?;
    let mapped = json_file(&work.join("cells.json"))?;
    let ports = &mapped["modules"][&intent.top]["ports"];
    ensure!(
        cells["dut"]["type"] == intent.top
            && object(pins)?.keys().eq(object(ports)?.keys())
            && object(pins)?.len() == object(external)?.len()
            && object(cells)?.len() == if generated { 3 } else { 1 },
        "E_BOARD: wrong cell or port inventory"
    );
    for (name, connection) in object(pins)? {
        if generated && name == target {
            continue;
        }
        ensure!(
            *connection == external[name]["bits"],
            "E_BOARD: wrong dut.{name} connection"
        );
    }
    if generated {
        let inv = r.inverter.as_ref().ok_or("E_BOARD: missing inverter")?;
        let reset = r.inactive.keys().next().ok_or("E_BOARD: missing reset")?;
        let d = &cells["divider"]["connections"];
        let f = &cells["feedback"]["connections"];
        let mut distinct = BTreeSet::new();
        for key in [&r.clock, &r.output, &r.data, reset] {
            ensure!(
                distinct.insert(usize_value(&d[key][0])?),
                "E_BOARD: aliased divider pin {key}"
            );
        }
        ensure!(
            cells["divider"]["type"] == r.cell
                && cells["feedback"]["type"] == inv.cell
                && d[&r.output] == f[&inv.input]
                && d[&r.output] == pins[target]
                && d[&r.data] == f[&inv.output]
                && d[&r.clock] == external[source]["bits"]
                && d[reset] == external["xumi_div_reset_n"]["bits"],
            "E_BOARD: wrong divider, source or feedback"
        );
    }
    Ok(())
}
