//! A passive SV checker must bind to the receiver's actual parameters. The
//! checked verification IR gives us rule identity, not symbolic literals,
//! pin shapes or history depths; those come from the original syntax.
use super::hardware::Wire;
use super::*;
use crate::syntax::{Phase, Property, PropertyKind, Verification};

const OUTPUTS: [&str; 3] = ["xumi_hit", "xumi_checked", "xumi_failed"];

struct Term {
    wire: Wire,
    ready: String,
}

impl Term {
    fn current(wire: Wire) -> Self {
        Self {
            wire,
            ready: "1'b1".into(),
        }
    }
}

#[derive(Default)]
struct Observer {
    sv: Emitter,
    updates: Lines,
    nodes: usize,
}

impl Observer {
    fn interface(&mut self, module: &Module) -> Result<()> {
        let sv = &mut self.sv;
        sv.parameters(module)?;
        // The DUT already issues the sample-coverage notice. Keep the same
        // mandatory parameter checks but do not repeat the notice per rule.
        sv.body.clear();
        for data in &module.data {
            if let Some(array) = &data.array {
                sv.array(&data.name, array)?;
            }
        }
        for port in &module.ports {
            let name = &port.name.text;
            let kind = match &port.ty {
                Type::Clock | Type::Reset => Kind::Bit,
                ty => sv.ty(ty)?,
            };
            sv.ports.push((
                port.name.at,
                format!("input wire {}{}", kind.range(), ident(name)),
            ));
            sv.signals.insert(name.clone(), kind);
        }
        for pin in OUTPUTS {
            if sv.constants.contains_key(pin) || sv.signals.contains_key(pin) {
                return Err(unsupported(
                    module.name.at,
                    format!("monitor output {pin} conflicts with the design interface"),
                ));
            }
            sv.ports
                .push((module.name.at, format!("output wire {pin}")));
        }
        Ok(())
    }

    fn read(&self, e: &Expr) -> Result<Wire> {
        let ExprKind::Ref(name) = &e.kind else {
            return Err(unsupported(e.at, "history requires a named signal"));
        };
        let kind = self
            .sv
            .signals
            .get(name)
            .ok_or_else(|| unsupported(e.at, format!("{name} is not a top-level port")))?;
        Ok(Wire {
            kind: kind.clone(),
            sv: ident(name).into_owned(),
        })
    }

    fn past(&mut self, e: &Expr, depth: Option<&Expr>) -> Result<Term> {
        let pin = self.read(e)?;
        let n = if let Some(bound) = depth {
            let raw = self.sv.natural(bound)?;
            self.sv.dimension(bound.at, raw, 4096)
        } else {
            "1".into()
        };
        let w = pin.kind.width();
        let bits = self
            .sv
            .dimension(e.at, format!("(64'({n}) * {w})"), i32::MAX as u32);
        if self.updates.is_empty() {
            self.sv.body.push((e.at, "  integer xumi$age;".into()));
        }
        let history = format!("xumi$past{}", self.updates.len());
        self.sv
            .body
            .push((e.at, format!("  reg [{bits}-1:0] {history};")));
        self.updates.push((
            e.at,
            format!("      {history} <= ({history} << {w}) | {};", pin.sv),
        ));
        Ok(Term {
            wire: Wire {
                sv: format!("{history}[{bits}-1 -: {w}]"),
                kind: pin.kind,
            },
            ready: format!("(xumi$age >= {n})"),
        })
    }

    fn binary(&mut self, at: Span, op: &str, a: Term, b: Term) -> Result<Term> {
        let kind = if matches!(op, "&" | "|" | "^") {
            Kind::Bit
        } else if a.wire.kind == Kind::Natural {
            b.wire.kind.clone()
        } else {
            a.wire.kind.clone()
        };
        let lhs = self.sv.fit(a.wire, &kind, at)?;
        let rhs = self.sv.fit(b.wire, &kind, at)?;
        let mut ready = format!("({} && {})", a.ready, b.ready);
        // Warmup is not a zero. As in the native monitor, a known false AND
        // or known true OR can still determine the result during warmup.
        if matches!(op, "&" | "|") {
            let neg = if op == "&" { "!" } else { "" };
            write!(
                ready,
                " || ({} && {neg}({lhs})) || ({} && {neg}({rhs}))",
                a.ready, b.ready
            )
            .unwrap();
        }
        let i = self.nodes;
        self.nodes += 1;
        self.sv
            .body
            .push((at, format!("  wire xumi$v{i} = {lhs} {op} {rhs};")));
        self.sv
            .body
            .push((at, format!("  wire xumi$ready{i} = {ready};")));
        Ok(Term {
            wire: Wire {
                sv: format!("xumi$v{i}"),
                kind: Kind::Bit,
            },
            ready: format!("xumi$ready{i}"),
        })
    }

    fn term(&mut self, e: &Expr) -> Result<Term> {
        match &e.kind {
            ExprKind::Ref(name) if !self.sv.constants.contains_key(name) => {
                self.read(e).map(Term::current)
            }
            ExprKind::Number(_) | ExprKind::Ref(_) => Ok(Term::current(Wire {
                kind: Kind::Natural,
                sv: self.sv.natural(e)?,
            })),
            ExprKind::Not(child) => {
                let mut term = self.predicate(child)?;
                term.wire.sv = format!("!({})", term.wire.sv);
                Ok(term)
            }
            ExprKind::Call(name, args) => match (name.as_str(), args.as_slice()) {
                ("past", [pin, depth]) => self.past(pin, Some(depth)),
                ("stable", [pin]) => {
                    let now = Term::current(self.read(pin)?);
                    let prior = self.past(pin, None)?;
                    self.binary(e.at, "==", now, prior)
                }
                _ => Err(unsupported(e.at, "not a port history expression")),
            },
            ExprKind::Binary(op, lhs, rhs) => {
                let a = self.term(lhs)?;
                let b = self.term(rhs)?;
                self.binary(e.at, op, a, b)
            }
            _ => Err(unsupported(
                e.at,
                "not an exportable verification expression",
            )),
        }
    }

    fn predicate(&mut self, e: &Expr) -> Result<Term> {
        let term = self.term(e)?;
        Ok(Term {
            wire: Wire {
                sv: self.sv.fit(term.wire, &Kind::Bit, e.at)?,
                kind: Kind::Bit,
            },
            ready: term.ready,
        })
    }

    fn lower(mut self, block: &Verification, rule: &Property, module: &Module) -> Result<Emitter> {
        let at = rule.name.at;
        if rule.kind != PropertyKind::Assert || block.phase != Phase::Before {
            return Err(unsupported(at, "expected a before-edge assertion"));
        }
        let Some((active, reset)) = &block.reset else {
            return Err(unsupported(at, "a synchronous reset is required"));
        };
        if block.edge.text != "rising"
            || module.domains.len() != 1
            || module.domains[0]
                .reset
                .as_ref()
                .is_none_or(|r| r.mode != ResetMode::Sync)
        {
            return Err(unsupported(
                at,
                "expected a single rising domain with synchronous reset",
            ));
        }
        if block.require.is_some()
            || rule
                .within
                .as_ref()
                .is_some_and(|e| !matches!(&e.kind, ExprKind::Number(n) if n == "0"))
        {
            return Err(unsupported(
                at,
                "assumption gates and response windows need native verification",
            ));
        }
        self.interface(module)?;
        let mut clear = format!("{}{}", if *active { "" } else { "!" }, ident(&reset.text));
        if let Some(e) = &block.cancel {
            write!(clear, " || {}", self.predicate(e)?.wire.sv).unwrap();
        }
        let enable = match &block.enable {
            Some(e) => self.predicate(e)?.wire.sv,
            None => "1'b1".into(),
        };
        // Before-edge history advances on enabled samples, not on every
        // physical edge or only on the subset where the rule is triggered.
        let condition = self.predicate(&rule.predicate)?;
        let mut trigger = format!("!({clear}) && {enable} && {}", condition.ready);
        if let Some(e) = &rule.when {
            let when = self.predicate(e)?;
            write!(trigger, " && {} && {}", when.ready, when.wire.sv).unwrap();
        }
        let body = &mut self.sv.body;
        if !self.updates.is_empty() {
            let clock = ident(&block.clock.text);
            body.push((at, format!("  always @(posedge {clock}) begin")));
            body.push((at, format!("    if ({clear}) xumi$age <= 0;")));
            body.push((at, format!("    else if ({enable}) begin")));
            body.push((
                at,
                "      if (xumi$age < 4096) xumi$age <= xumi$age + 1;".into(),
            ));
            body.extend(self.updates);
            body.push((at, "    end".into()));
            body.push((at, "  end".into()));
        }
        body.push((at, format!("  assign xumi_hit = {trigger};")));
        body.push((at, "  assign xumi_checked = xumi_hit;".into()));
        body.push((
            at,
            format!(
                "  assign xumi_failed = xumi_hit && !({});",
                condition.wire.sv
            ),
        ));
        Ok(self.sv)
    }
}

pub(super) fn render(
    build: &Build,
    module: &Module,
    required: &BTreeSet<String>,
) -> Result<(Value, String)> {
    let mut generated = String::new();
    let mut rules = Vec::new();
    let mut missing = required.clone();
    let mut count = 0;
    let mut line = 1;
    let mut seen = BTreeSet::new();
    let names = design_names(build);
    let assertions: BTreeMap<_, _> = module
        .verification
        .iter()
        .flat_map(|block| {
            block
                .rules
                .iter()
                .map(move |rule| (rule.name.text.as_str(), (block, rule)))
        })
        .collect();
    for symbol in &build.order {
        let unit = &build.definitions[symbol];
        if !seen.insert(&unit.design.module) {
            continue;
        }
        for block in unit.verification_blocks() {
            for rule in &block.rules {
                let name = format!("XumiCheck_{}", rule.name);
                let mut row = json!({
                    "definition":unit.design.module, "source":unit.design.source, "at":rule.at,
                    "clock":block.clock, "edge":block.edge, "phase":block.phase,
                    "kind":rule.kind, "name":rule.name, "module":null, "reason":null
                });
                let top = symbol == &build.top;
                let result = if !top {
                    Err(unsupported(rule.at, "rule belongs to a child definition"))
                } else if names.contains(name.as_str()) {
                    Err(unsupported(
                        rule.at,
                        format!("monitor name {name} conflicts with a design module"),
                    ))
                } else if let Some(&(b, r)) = assertions.get(rule.name.as_str()) {
                    Observer::default().lower(b, r, module)
                } else {
                    Err(unsupported(rule.at, "missing symbolic assertion source"))
                };
                match result {
                    Ok(emitter) => {
                        missing.remove(&rule.name);
                        let (text, sites, checks) = emitter.emit_module(
                            &name,
                            module,
                            &source_path(&unit.design.source),
                            &names,
                        );
                        row["status"] = json!("exported");
                        row["module"] = json!(name);
                        row["first_line"] = json!(line);
                        line += sites.len();
                        row["last_line"] = json!(line - 1);
                        row["requirements"] = Value::Array(checks);
                        generated.push_str(&text);
                        count += 1;
                    }
                    Err(e) if top && required.contains(&rule.name) => {
                        return Err(Error::new(
                            e.at,
                            "E_EXPORT_RULE",
                            format!("{}: {}", rule.name, e.message),
                        ));
                    }
                    Err(e) => {
                        row["status"] = json!("unsupported");
                        row["reason"] = json!(e.message);
                    }
                }
                rules.push(row);
            }
        }
    }
    if !missing.is_empty() {
        return Err(Error::new(
            module.name.at,
            "E_EXPORT_RULE",
            format!("missing top-level rules {missing:?}"),
        ));
    }
    let status = match count {
        0 if rules.is_empty() => "none",
        0 => "unsupported",
        n if n == rules.len() => "exported",
        _ => "partial",
    };
    Ok((
        json!({
            "file":(count > 0).then_some("checks.sv"), "status":status, "execution":"not_run",
            "required":required,"rules":rules,
        }),
        generated,
    ))
}
