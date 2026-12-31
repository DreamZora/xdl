//! Passive observers: the consumer supplies the pins of its actual DUT.
//! "past" has a validity bit independent of the sampled value. In particular,
//! a false operand of AND can decide the result before the other side is warm.
use crate::commands::properties::verilog::{self, id};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use xumi::ir::Role;
use xumi::project::Build;
use xumi::syntax::{Phase, PropertyKind};
use xumi::verification::{Block, Node, Rule};

type Ports = BTreeMap<String, usize>;

/// A block can also contain internal-only rules. Only walk the expressions of
/// this rule and its guards. Indices are topologically ordered by elaboration.
fn dependencies(block: &Block, rule: &Rule) -> BTreeSet<usize> {
    let mut stack = vec![rule.predicate];
    stack.extend(rule.when);
    stack.extend(block.cancel);
    stack.extend(block.enable);
    let mut seen = BTreeSet::new();
    while let Some(i) = stack.pop() {
        if seen.insert(i) {
            match block.expressions[i] {
                Node::Not { operand } => stack.push(operand),
                Node::Binary { left, right, .. } => stack.extend([left, right]),
                _ => (),
            }
        }
    }
    seen
}

fn operand_width(block: &Block, i: usize) -> usize {
    match block.expressions[i] {
        Node::Read { signal, .. } => block.signals[signal].width,
        _ => 1,
    }
}

fn expressions(block: &Block, used: &BTreeSet<usize>, text: &mut String) {
    // Literal nodes hold the checked bit pattern. Size them with the other
    // operand before a signed comparison (including negative constants).
    let mut widths = BTreeMap::new();
    for &i in used {
        if let Node::Binary { left, right, .. } = block.expressions[i] {
            widths.insert(left, operand_width(block, right));
            widths.insert(right, operand_width(block, left));
        }
    }
    for &i in used {
        let mut width = operand_width(block, i);
        let mut ready = "1'b1".to_string();
        let value = match &block.expressions[i] {
            Node::Literal { value } => {
                width = widths.get(&i).copied().unwrap_or(1);
                format!("{width}'d{value}")
            }
            Node::Read { signal, ago: 0 } => id(&block.signals[*signal].pin),
            Node::Read { signal, ago } => {
                ready = format!("xumi$age >= {ago}");
                let end = ago * width;
                format!("xumi$past{signal}[{}:{}]", end - 1, end - width)
            }
            Node::Not { operand } => {
                ready = format!("xumi$ready{operand}");
                format!("!xumi$v{operand}")
            }
            Node::Binary {
                operator,
                left,
                right,
                sign_bit,
            } => {
                ready = format!("(xumi$ready{left} && xumi$ready{right})");
                if matches!(operator.as_str(), "&" | "|") {
                    let neg = if operator == "&" { "!" } else { "" };
                    for side in [left, right] {
                        write!(ready, " || (xumi$ready{side} && {neg}xumi$v{side})").unwrap();
                    }
                }
                if sign_bit.is_some() {
                    format!("$signed(xumi$v{left}) {operator} $signed(xumi$v{right})")
                } else {
                    format!("xumi$v{left} {operator} xumi$v{right}")
                }
            }
        };
        writeln!(text, "wire [{}:0] xumi$v{i} = {value};", width - 1).unwrap();
        writeln!(text, "wire xumi$ready{i} = {ready};").unwrap();
    }
}

fn observer(
    build: &Build,
    ports: &Ports,
    block: &Block,
    rule: &Rule,
    module: &str,
) -> Result<String, String> {
    if rule.kind != PropertyKind::Assert {
        return Err("not an assertion".into());
    }
    if block.phase != Phase::Before {
        return Err("only before-edge sampling is supported".into());
    }
    if build.root().design.domains.len() != 1
        || block.edge != "rising"
        || block.reset_mode != Some("sync")
    {
        return Err("requires a single rising domain with synchronous reset".into());
    }
    if block.require.is_some() || rule.within.is_some_and(|n| n > 0) {
        return Err("assumption gates and open response windows need native verification".into());
    }
    if build.definitions.contains_key(module) {
        return Err(format!(
            "monitor name {module} conflicts with a design definition"
        ));
    }
    for pin in verilog::OUTPUTS.into_iter().chain(["xumi_live"]) {
        if ports.contains_key(pin) {
            return Err(format!("monitor pin {pin} conflicts with a design port"));
        }
    }
    let used = dependencies(block, rule);
    let mut depths = BTreeMap::new();
    for &index in &used {
        if let Node::Read { signal, ago } = block.expressions[index] {
            let pin = &block.signals[signal].pin;
            if !ports.contains_key(pin) {
                return Err(format!("{pin} is not a top-level port"));
            }
            if ago > 0 {
                let depth = depths.entry(signal).or_insert(0);
                *depth = ago.max(*depth);
            }
        }
    }
    let mut text = verilog::header(module, ports.iter());
    let mut updates = String::new();
    if let Some(depth) = depths.values().max() {
        writeln!(text, "integer xumi$age;").unwrap();
        writeln!(
            updates,
            "        if (xumi$age < {depth}) xumi$age <= xumi$age + 1;"
        )
        .unwrap();
        for (&signal, depth) in &depths {
            let tap = &block.signals[signal];
            let bits = tap
                .width
                .checked_mul(*depth)
                .filter(|&size| size <= i32::MAX as usize)
                .ok_or("history vector exceeds the Verilog index range")?;
            writeln!(text, "reg [{}:0] xumi$past{signal};", bits - 1).unwrap();
            writeln!(
                updates,
                "        xumi$past{signal} <= (xumi$past{signal} << {}) | {{{}}};",
                tap.width,
                id(&tap.pin)
            )
            .unwrap();
        }
    }
    expressions(block, &used, &mut text);
    let reset = block.reset.as_ref().unwrap();
    let mut clear = format!(
        "{}{}",
        if reset.active_high { "" } else { "!" },
        id(&reset.signal)
    );
    if let Some(i) = block.cancel {
        write!(clear, " || xumi$v{i}").unwrap();
    }
    let enable = block
        .enable
        .map_or_else(|| "1'b1".to_string(), |i| format!("xumi$v{i}"));
    if !updates.is_empty() {
        writeln!(
            text,
            "always @(posedge {}) begin
    if ({clear}) xumi$age <= 0;
    else if ({enable}) begin
{updates}    end
end",
            id(&block.clock)
        )
        .unwrap();
    }
    let mut fire = format!("xumi$ready{}", rule.predicate);
    if let Some(i) = rule.when {
        write!(fire, " && xumi$ready{i} && xumi$v{i}").unwrap();
    }
    verilog::gate(&mut text, &format!("!({clear}) && {enable}"), &fire);
    verilog::assertion(&mut text, &format!("!xumi$v{}", rule.predicate));
    text.push_str("endmodule\n");
    Ok(text)
}

pub(super) fn render(
    build: &Build,
    required: &BTreeSet<String>,
) -> Result<(Value, String), String> {
    let ports = build
        .root()
        .design
        .signals
        .iter()
        .filter(|pin| matches!(pin.role, Role::Input | Role::Output { .. }))
        .map(|pin| (pin.name.clone(), pin.ty.width()))
        .collect();
    let mut rules = Vec::new();
    let mut generated = String::new();
    let mut count = 0;
    let mut missing = required.clone();
    for symbol in &build.order {
        let unit = &build.definitions[symbol];
        for block in unit.verification_blocks() {
            for rule in &block.rules {
                let module = format!("XumiCheck_{}", rule.name);
                let mut row = json!({
                    "definition":symbol, "source":unit.design.source, "at":rule.at,
                    "clock":block.clock, "edge":block.edge, "phase":block.phase,
                    "kind":rule.kind, "name":rule.name, "module":null, "reason":null
                });
                let result = if symbol == &build.top {
                    observer(build, &ports, block, rule, &module)
                } else {
                    Err("rule belongs to a child definition".into())
                };
                match result {
                    Ok(rtl) => {
                        missing.remove(&rule.name);
                        count += 1;
                        row["status"] = json!("exported");
                        row["module"] = json!(module);
                        generated.push_str(&rtl);
                    }
                    Err(reason) => {
                        if symbol == &build.top && required.contains(&rule.name) {
                            return Err(format!(
                                "{}:{}:{}: E_EXPORT_RULE: {}: {reason}",
                                unit.design.source, rule.at.line, rule.at.column, rule.name
                            ));
                        }
                        row["status"] = json!("unsupported");
                        row["reason"] = json!(reason);
                    }
                }
                rules.push(row);
            }
        }
    }
    if !missing.is_empty() {
        return Err(format!(
            "E_EXPORT_RULE: missing top-level rules {missing:?}"
        ));
    }
    let status = match count {
        0 if rules.is_empty() => "none",
        0 => "unsupported",
        n if n == rules.len() => "exported",
        _ => "partial",
    };
    let report = json!({
        "file":(count>0).then_some("checks.v"), "status":status, "execution":"not_run",
        "required":required,"rules":rules,
    });
    Ok((report, generated))
}
