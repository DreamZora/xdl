//! A word per address, with balanced select and read trees for sparse banks.
use super::{Access, Table};

fn or(terms: &[String]) -> String {
    match terms {
        [] => "0".into(),
        [one] => one.clone(),
        _ => {
            let (left, right) = terms.split_at(terms.len() / 2);
            format!("({} | {})", or(left), or(right))
        }
    }
}

pub(super) fn render(table: &Table) -> String {
    let mut inputs = vec![
        "in clk: clock".to_owned(),
        "in rst: bit".into(),
        "in req: bit".into(),
        "in wr: bit".into(),
        "in addr: uint[32]".into(),
        "in wdata: uint[32]".into(),
        "in wstrb: uint[4]".into(),
        "in ready: bit".into(),
    ];
    let mut outputs = vec![
        "out ack: bit".into(),
        "out err: bit".into(),
        "out rdata: uint[32]".into(),
    ];
    let mut regs = Vec::new();
    let mut logic = vec!["let complete = req & ready".to_owned()];
    let mut updates = Vec::new();
    let mut drivers = Vec::new();
    let mut selects = Vec::new();
    let mut writes = Vec::new();
    let mut reads = Vec::new();

    if table.registers.iter().any(|r| r.access.writable()) {
        logic.push(
            "let strobes = cat(cat(repeat(bit_at(wstrb, 3), 8), repeat(bit_at(wstrb, 2), 8)), \
                    cat(repeat(bit_at(wstrb, 1), 8), repeat(bit_at(wstrb, 0), 8)))"
                .into(),
        );
    }
    if table.registers.iter().any(|r| r.width < 32) {
        logic.push("let zero: bit = 0".into());
    }
    for r in &table.registers {
        let name = &r.name;
        let word = format!("uint[{}]", r.width);
        let select = format!("at_{name}");
        logic.push(format!("let {select} = addr == {}", r.offset));
        if r.access.writable() {
            writes.push(select.clone());
            let msb = r.width - 1;
            logic.push(format!("let mask_{name} = slice(strobes, {msb}, 0)"));
            logic.push(format!(
                "let data_{name} = slice(wdata, {msb}, 0) & mask_{name}"
            ));
        }
        let mut value = if r.access == Access::Ro {
            inputs.push(format!("in hw_{name}: {word}"));
            format!("hw_{name}")
        } else {
            if r.access.has_set() {
                inputs.push(format!("in set_{name}: {word}"));
            }
            let mask = r.mask;
            let expr = match r.access {
                Access::Rw => format!(
                    "complete & wr & {select} ? ((r_{name} & (mask_{name} ^ {mask})) | data_{name}) : r_{name}"
                ),
                Access::W1c => format!(
                    "(complete & wr & {select} ? (r_{name} & (data_{name} ^ {mask})) : r_{name}) | set_{name}"
                ),
                Access::Rc => format!("(complete & !wr & {select} ? 0 : r_{name}) | set_{name}"),
                Access::Ro => unreachable!(),
            };
            outputs.push(format!("out q_{name}: {word}"));
            regs.push(format!("reg r_{name}: {word} = {}", r.reset));
            updates.push(format!("next r_{name} = {expr}"));
            drivers.push(format!("drive q_{name} = r_{name}"));
            format!("r_{name}")
        };
        if r.width != 32 {
            value = format!("cat(repeat(zero, {}), {value})", 32 - r.width);
        }
        // Avoid the RAM keywords read_old, read_new and read_now. Using a
        // separate prefix cannot collide with another read_<register>.
        let read = match name.as_str() {
            "old" | "new" | "now" => format!("value_{name}"),
            _ => format!("read_{name}"),
        };
        logic.push(format!("let {read} = {select} ? {value} : 0"));
        reads.push(read);
        selects.push(select);
    }
    logic.push(format!(
        "let allowed: bit = wr ? {} : {}",
        or(&writes),
        or(&selects)
    ));
    drivers.push("drive ack = complete".into());
    drivers.push("drive err = complete & !allowed".into());
    drivers.push(format!("drive rdata = complete & !wr ? {} : 0", or(&reads)));

    inputs.extend(outputs);
    regs.extend(logic);
    regs.extend(updates);
    regs.extend(drivers);
    format!(
        "module {}(\n    {}\n) {{\n    sync rising(clk) reset high(rst) {{\n        {}\n    }}\n}}\n",
        table.module, inputs.join(",\n    "), regs.join("\n        ")
    )
}
