//! One connection produces both a normal Xumi expression and the corresponding
//! driver rule. Once emitted the rule can check hand edits independently.
use super::{Chain, Layout, Path};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::fmt::Write;

struct Expr {
    text: String,
    rule: Value,
}

fn pin(name: impl Into<String>) -> Expr {
    let text = name.into();
    Expr {
        rule: json!(text),
        text,
    }
}

fn bit(name: &str, index: usize) -> Expr {
    Expr {
        text: format!("bit_at({name}, {index})"),
        rule: json!(["bit_at", index, name]),
    }
}

fn cat(high: Expr, low: Expr) -> Expr {
    Expr {
        text: format!("cat({}, {})", high.text, low.text),
        rule: json!(["cat", high.rule, low.rule]),
    }
}

// Balanced concatenation, lane zero in the low bits.
fn collect(n: usize, flag: bool, item: impl Fn(usize) -> Expr) -> Expr {
    fn tree(base: usize, n: usize, item: &impl Fn(usize) -> Expr) -> Expr {
        if n == 1 {
            return item(base);
        }
        let split = n / 2;
        cat(tree(base + split, n - split, item), tree(base, split, item))
    }
    let mut expr = tree(0, n, &item);
    if n == 1 && flag {
        expr.text = format!("repeat({}, 1)", expr.text);
        expr.rule = json!(["slice", 0, 0, expr.rule]);
    }
    expr
}

// array_of receives low lane first. The elaborator concatenates high to
// low in adjacent pairs. Keep this independent of the user's driver graph,
// including when the number of lanes is odd or the array is a singleton.
fn lane_array(n: usize, width: usize, prev: impl Fn(usize) -> String) -> Expr {
    let fields = (0..n)
        .map(|i| format!("{}.data", prev(i)))
        .collect::<Vec<_>>();
    let mut rules = (0..n)
        .rev()
        .map(|i| json!(["slice", width - 1, 0, prev(i)]))
        .collect::<Vec<_>>();
    while rules.len() > 1 {
        let mut iter = rules.into_iter();
        rules = std::iter::from_fn(|| {
            let high = iter.next()?;
            Some(match iter.next() {
                Some(low) => json!(["cat", high, low]),
                None => high,
            })
        })
        .collect();
    }
    Expr {
        text: format!("array_of(Lanes, {})", fields.join(", ")),
        rule: rules.pop().unwrap(),
    }
}

struct Connections<'a> {
    c: &'a Chain,
    l: &'a Layout,
}

impl Connections<'_> {
    fn beat(&self, last: Expr, data: Expr) -> Expr {
        if self.l.named.is_some() {
            Expr {
                text: format!("Beat(last = {}, data = {})", last.text, data.text),
                rule: json!(["cat", last.rule, data.rule]),
            }
        } else {
            cat(last, data)
        }
    }

    fn data(&self, i: usize, lane: usize) -> Expr {
        let (c, l) = (self.c, self.l);
        let w = l.word;
        if i == 0 {
            if l.before_merge(i) {
                let word = Expr {
                    text: format!("src.data[{lane}]"),
                    rule: if l.lanes == 1 {
                        json!("src.data")
                    } else {
                        json!(["slice", (lane + 1) * w - 1, lane * w, "src.data"])
                    },
                };
                return self.beat(bit("last", lane), word);
            }
            return pin("src.data");
        }
        let prev = |j| format!("{}.dst.data", l.instance(c, i - 1, j));
        if l.merge == Some(i) {
            if l.named.is_some() {
                return lane_array(l.lanes, w, prev);
            }
            let mut words = collect(l.lanes, false, |j| {
                let name = prev(j);
                Expr {
                    text: format!("slice({name}, {}, 0)", w - 1),
                    rule: json!(["slice", w - 1, 0, name]),
                }
            });
            words.text = format!("Lanes({})", words.text);
            return words;
        }
        let data = pin(prev(lane));
        if l.merge == Some(i - 1) {
            self.beat(pin(format!("{}.final_item", c.steps[i - 1].name)), data)
        } else {
            data
        }
    }

    fn valid(&self, i: usize, lane: usize) -> Expr {
        let (c, l) = (self.c, self.l);
        if i == 0 {
            return if l.before_merge(i) {
                bit("src.valid", lane)
            } else {
                pin("src.valid")
            };
        }
        let item = |j| pin(format!("{}.dst.valid", l.instance(c, i - 1, j)));
        if l.merge == Some(i) {
            collect(l.lanes, true, item)
        } else {
            item(lane)
        }
    }

    fn last(&self, i: usize) -> Expr {
        let (c, l) = (self.c, self.l);
        if i == 0 {
            return pin("last");
        }
        collect(l.lanes, true, |j| {
            let name = format!("{}.dst.data", l.instance(c, i - 1, j));
            let mut flag = bit(&name, l.word);
            if l.named.is_some() {
                flag.text = format!("{name}.last");
            }
            flag
        })
    }

    fn ready(&self, next: usize, lane: usize) -> Expr {
        let (c, l) = (self.c, self.l);
        if next == c.steps.len() {
            return pin("dst.ready");
        }
        let item = |j| format!("{}.src.ready", l.instance(c, next, j));
        if next == 0 && l.before_merge(next) {
            collect(l.lanes, true, |j| pin(item(j)))
        } else if next > 0 && l.merge == Some(next) {
            bit(&item(0), lane)
        } else {
            pin(item(lane))
        }
    }
}

struct Generator<'a> {
    top: &'a str,
    checks: Map<String, Value>,
    tx: String,
    rx: String,
}

impl Generator<'_> {
    fn block(&mut self, domain: &str) -> &mut String {
        if domain == "rx" {
            &mut self.rx
        } else {
            &mut self.tx
        }
    }

    fn output(&mut self, domain: &str, target: &str, width: usize, value: Expr) {
        self.checks.insert(
            format!("{}.{target}", self.top),
            json!(["drive", width, ["origin", value.rule]]),
        );
        writeln!(
            self.block(domain),
            "        drive {target} = {}",
            value.text
        )
        .unwrap();
    }

    fn stage(&mut self, links: &Connections, i: usize, lane: usize, module: &str) {
        let (c, l) = (links.c, links.l);
        let step = &c.steps[i];
        let name = l.instance(c, i, lane);
        let width = l.width(i);
        let mut params = Vec::new();
        if step.width_param.is_none() {
            params.push(format!("T = {}", l.type_name(i)));
        }
        for (k, v) in step.values(width) {
            params.push(format!("{k} = {v}"));
        }
        // Give the type conversion its own declaration. Its producer is a
        // concatenation of payload slices, not the array constructor itself.
        let mut data = links.data(i, lane);
        if step.lanes.is_some() && i != 0 {
            writeln!(
                self.block(l.domain(i)),
                "        let lane_words = {}",
                data.text
            )
            .unwrap();
            data.text = "lane_words".into();
        }
        let mut inputs = Vec::new();
        let mut add = |key: &str, width: usize, value: Expr, control: bool| {
            let rule = if control {
                value.rule
            } else {
                json!(["origin", value.rule])
            };
            self.checks.insert(
                format!("{}.{name}.{key}", self.top),
                json!(["input", width, rule]),
            );
            inputs.push(format!("{key} = {}", value.text));
        };
        let domain = l.domain(i);
        if step.crossing {
            add("clk_src", 1, pin(&c.clock), true);
            add("clk_dst", 1, pin(c.output_clock.as_ref().unwrap()), true);
            if let Some(reset) = &c.output_reset {
                add("rst_src", 1, pin(&c.reset), true);
                add("rst_dst", 1, pin(reset), true);
            } else {
                add("rst", 1, pin(&c.reset), true);
            }
        } else {
            let (clk, rst) = if domain == "tx" {
                (&c.clock, &c.reset)
            } else {
                (
                    c.output_clock.as_ref().unwrap(),
                    c.output_reset.as_ref().unwrap_or(&c.reset),
                )
            };
            add("clk", 1, pin(clk), true);
            add("rst", 1, pin(rst), true);
        }
        for (key, bits) in &step.zero {
            add(
                key,
                *bits,
                Expr {
                    text: "0".into(),
                    rule: json!(0),
                },
                false,
            );
        }
        if let Some(n) = step.lanes {
            add("last", n, links.last(i), false);
        }
        let n = step.lanes.unwrap_or(1);
        add("src.data", n * width, data, false);
        add("src.valid", n, links.valid(i, lane), false);
        add("dst.ready", 1, links.ready(i + 1, lane), false);
        let block = self.block(domain);
        writeln!(block, "        // #/chain/steps/{i}: {}", step.component).unwrap();
        writeln!(
            block,
            "        inst {name} = {module}[{}](\n            {}\n        )",
            params.join(", "),
            inputs.join(",\n            ")
        )
        .unwrap();
    }
}

pub(super) fn generate(path: &Path, l: &Layout) -> Result<(String, Value), String> {
    let top = &path.top;
    let c = &path.chain;
    let tx = &c.clock;
    let rst = &c.reset;
    let mut src = String::new();
    let mut imports = BTreeMap::new();
    let mut modules = Vec::new();
    for step in &c.steps {
        let (key, member) = step.component.rsplit_once('.').unwrap();
        let id = imports.len();
        let alias = imports.entry(key).or_insert_with(|| {
            let alias = format!("lib_{id}");
            writeln!(src, "import {key} as {alias}").unwrap();
            alias
        });
        modules.push(format!("{alias}.{member}"));
    }
    writeln!(src, "\nmodule {top}(").unwrap();
    let mode = c.mode.name();
    let mut domains = format!("    domain tx = rising({tx}) reset {mode} high({rst})\n");
    if let Some(clk) = &c.output_clock {
        let reset = c.output_reset.as_ref().unwrap_or(rst);
        write!(src, "    in {tx}: clock, in {clk}: clock, in {rst}: reset,").unwrap();
        if c.output_reset.is_some() {
            write!(src, " in {reset}: reset,").unwrap();
        }
        src.push('\n');
        writeln!(
            domains,
            "    domain rx = rising({clk}) reset {mode} high({reset})"
        )
        .unwrap();
    } else {
        writeln!(src, "    in {tx}: clock, in {rst}: reset,").unwrap();
    }
    let n = l.lanes;
    if let Some(i) = l.merge {
        writeln!(
            src,
            "    sink src: Ports @tx, in last: uint[{n}] @tx, out grant: uint[{n}] @{},",
            l.domain(i)
        )
        .unwrap();
    } else {
        writeln!(src, "    sink src: Link @tx,").unwrap();
    }
    writeln!(
        src,
        "    source dst: Link @{}\n) {{",
        l.domain(c.steps.len())
    )
    .unwrap();
    if let Some(payload) = &l.named {
        src.push_str(&payload.declarations);
        if l.merge.is_some() {
            writeln!(
                src,
                "    struct Beat {{ last: bit, data: {} }}",
                payload.name()
            )
            .unwrap();
        }
    }
    if let Some(merge) = l.merge {
        writeln!(src, "    array Lanes[{n}]: {}", l.type_name(merge)).unwrap();
        writeln!(
            src,
            "    interface Ports {{ out data: Lanes, out valid: uint[{n}], in ready: uint[{n}] }}"
        )
        .unwrap();
    }
    writeln!(
        src,
        "    interface Link {{ out data: {}, out valid: bit, in ready: bit }}",
        l.type_name(c.steps.len())
    )
    .unwrap();
    src.push_str(&domains);
    let links = Connections { c, l };
    let mut writer = Generator {
        top,
        tx: String::new(),
        rx: String::new(),
        checks: Map::new(),
    };
    for (i, module) in modules.iter().enumerate() {
        for lane in 0..l.copies(i) {
            writer.stage(&links, i, lane, module);
            if src.len() + writer.tx.len() + writer.rx.len() > 4 << 20 {
                return Err("chain exceeded 4 MiB generated source".into());
            }
        }
    }
    writer.output("tx", "src.ready", n, links.ready(0, 0));
    if let Some(i) = l.merge {
        writer.output(
            l.domain(i),
            "grant",
            n,
            pin(format!("{}.grant", c.steps[i].name)),
        );
    }
    let end = c.steps.len();
    writer.output(l.domain(end), "dst.data", l.payload, links.data(end, 0));
    writer.output(l.domain(end), "dst.valid", 1, links.valid(end, 0));
    writeln!(src, "    sync tx {{\n{}    }}", writer.tx).unwrap();
    if l.crossing.is_some() {
        writeln!(src, "    sync rx {{\n{}    }}", writer.rx).unwrap();
    }
    src.push_str("}\n");
    let mut contract = json!({"top":top,"checks":writer.checks});
    if let Some(payload) = &l.named {
        contract["payloads"] = payload.contract(path, l);
    }
    Ok((src, contract))
}
