//! Resolve references against the same specialization and logical port
//! names as the hardware. A verification expression cannot create a wire.
use super::*;
use crate::syntax::{ExprKind, Verification};
use crate::verification::{Block, Node, Reset, Rule, Signal as Tap};

#[derive(Debug, PartialEq)]
struct Data {
    ty: Type,
    #[cfg(feature = "named-data")]
    layout: Option<crate::ir::SharedLayout>,
}

impl Data {
    const BIT: Self = Self {
        ty: Type::Bit,
        #[cfg(feature = "named-data")]
        layout: None,
    };

    fn layout(&self) -> Option<&str> {
        #[cfg(feature = "named-data")]
        if let Some(layout) = &self.layout {
            return Some(&layout.name);
        }
        None
    }
}

struct Scope<'a> {
    builder: &'a Builder,
    signals: Vec<Tap>,
    indices: BTreeMap<usize, usize>,
    expressions: Vec<Node>,
    history: bool,
}

impl Builder {
    pub(super) fn verification(&mut self, blocks: &[Verification]) -> Result<Vec<Block>> {
        let mut names = BTreeSet::new();
        let mut programs = Vec::new();
        for block in blocks {
            // A monitored edge cannot be silently replaced by the implicit
            // simulator's active edge. Require an exact hardware domain.
            let mut domains = self.design.domains.iter().filter(|(_, d)| {
                d.clock == block.clock.text
                    && matches!(
                        (d.edge, block.edge.text.as_str()),
                        (crate::ir::Edge::Rising, "rising")
                            | (crate::ir::Edge::Falling, "falling")
                            | (crate::ir::Edge::Both, "both")
                    )
                    && block.reset.as_ref().is_none_or(|(high, pin)| {
                        d.reset.as_ref() == Some(&pin.text) && *high == d.active_high
                    })
            });
            let (name, domain) = domains.next().ok_or_else(|| {
                Error::new(block.clock.at, "E_VERIFY", format!(
                    "no hardware domain for {}({}) with this reset; match its polarity and pin, or use reset none",
                    block.edge.text, block.clock.text))
            })?;
            if domains.next().is_some() {
                return Err(Error::new(
                    block.clock.at,
                    "E_VERIFY",
                    "ambiguous verification clock; select the domain with its reset",
                ));
            }
            let reset = block.reset.as_ref().map(|(high, pin)| Reset {
                signal: pin.text.clone(),
                active_high: *high,
            });
            let reset_mode = reset.as_ref().map(|_| match domain.mode {
                crate::ir::ResetMode::Sync => "sync",
                crate::ir::ResetMode::Async => "async",
                crate::ir::ResetMode::AsyncSync => "async_sync",
            });
            self.owner = Some(name.clone());
            let mut scope = Scope {
                builder: self,
                signals: vec![],
                indices: BTreeMap::new(),
                expressions: vec![],
                history: false,
            };
            let enable = scope.optional(&block.enable)?;
            let cancel = scope.optional(&block.cancel)?;
            let require = scope.optional(&block.require)?;
            scope.history = true;
            let mut rules = Vec::new();
            for rule in &block.rules {
                if !names.insert(&rule.name.text) {
                    return Err(Error::new(
                        rule.name.at,
                        "E_DUP",
                        format!("duplicate property {}", rule.name.text),
                    ));
                }
                let within = rule
                    .within
                    .as_ref()
                    .map(|n| {
                        if rule.when.is_none() {
                            return Err(Error::new(
                                n.at,
                                "E_VERIFY",
                                "within requires a when trigger",
                            ));
                        }
                        scope.bound(n, 0)
                    })
                    .transpose()?;
                rules.push(Rule {
                    name: rule.name.text.clone(),
                    kind: rule.kind,
                    at: rule.name.at,
                    when: scope.optional(&rule.when)?,
                    predicate: scope.predicate(&rule.predicate)?,
                    within,
                });
            }
            programs.push(Block {
                domain: name.clone(),
                reset_mode,
                clock: block.clock.text.clone(),
                edge: block.edge.text.clone(),
                phase: block.phase,
                reset,
                enable,
                cancel,
                require,
                signals: scope.signals,
                expressions: scope.expressions,
                rules,
            });
        }
        Ok(programs)
    }
}

impl Scope<'_> {
    fn push(&mut self, node: Node) -> usize {
        self.expressions.push(node);
        self.expressions.len() - 1
    }

    fn optional(&mut self, expression: &Option<Expr>) -> Result<Option<usize>> {
        expression.as_ref().map(|e| self.predicate(e)).transpose()
    }

    fn bound(&self, expr: &Expr, min: usize) -> Result<usize> {
        let n = self.builder.natural(expr)?;
        n.to_usize()
            .filter(|d| (min..=4096).contains(d))
            .ok_or_else(|| {
                Error::new(
                    expr.at,
                    "E_VERIFY",
                    format!(
                        "expected a bound in {min}..4096, got {}",
                        constant::display(&n)
                    ),
                )
            })
    }

    fn read(&mut self, expr: &Expr, ago: usize) -> Result<(usize, Data)> {
        let ExprKind::Ref(name) = &expr.kind else {
            return Err(Error::new(
                expr.at,
                "E_VERIFY",
                "history requires a named signal",
            ));
        };
        let &index = self.builder.index.get(name).ok_or_else(|| {
            Error::new(
                expr.at,
                "E_VERIFY",
                format!("unknown observed signal {name}"),
            )
        })?;
        let signal = &self.builder.design.signals[index];
        self.builder.check_owner(signal, expr.at)?;
        if signal.ty == Type::Clock {
            return Err(Error::new(
                expr.at,
                "E_VERIFY",
                "a clock is not a data signal",
            ));
        }
        let data = Data {
            ty: if signal.ty == Type::Reset {
                Type::Bit
            } else {
                signal.ty
            },
            #[cfg(feature = "named-data")]
            layout: self.builder.signal_layout(name).cloned(),
        };
        let tap = *self.indices.entry(index).or_insert_with(|| {
            self.signals.push(Tap {
                name: name.clone(),
                pin: signal.name.clone(),
                at: signal.at,
                width: signal.ty.width(),
                signed: matches!(signal.ty, Type::Sint(_)),
                layout: data.layout().map(str::to_owned),
                history: 0,
            });
            self.signals.len() - 1
        });
        self.signals[tap].history = self.signals[tap].history.max(ago);
        Ok((self.push(Node::Read { signal: tap, ago }), data))
    }

    fn literal(&mut self, e: &Expr, expected: &Data) -> Result<usize> {
        if let Some(name) = expected.layout() {
            return Err(Error::new(
                e.at,
                "E_VERIFY",
                format!("expected {name}, got an integer"),
            ));
        }
        let value = self.builder.constant_bits(e, expected.ty)?;
        Ok(self.push(Node::Literal { value }))
    }

    fn predicate(&mut self, e: &Expr) -> Result<usize> {
        match self.operand(e)? {
            Some((node, data)) if data == Data::BIT => Ok(node),
            Some((_, data)) => Err(Error::new(
                e.at,
                "E_VERIFY",
                format!("expected bit, got {:?}", data.ty),
            )),
            None => self.literal(e, &Data::BIT),
        }
    }

    // None denotes an unsized integer; fit it to the other operand before
    // emitting a literal, including signed range and two's complement rules.
    fn operand(&mut self, e: &Expr) -> Result<Option<(usize, Data)>> {
        let node = match &e.kind {
            ExprKind::Number(_) => return Ok(None),
            ExprKind::Ref(name) if self.builder.constants.contains_key(name) => return Ok(None),
            ExprKind::Ref(_) => return self.read(e,0).map(Some),
            ExprKind::Call(name,args) if matches!(name.as_str(),"past"|"stable") => {
                if !self.history {
                    return Err(Error::new(e.at,"E_VERIFY","enable, cancel and require use only current values"));
                }
                match (name.as_str(),args.as_slice()) {
                    ("past",[source,depth]) => return self.read(source,self.bound(depth,1)?).map(Some),
                    ("stable",[source]) => {
                        let left = self.read(source,0)?.0;
                        let right = self.read(source,1)?.0;
                        Node::Binary { operator: "==".into(), left, right, sign_bit: None }
                    }
                    _ => return Err(Error::new(e.at,"E_VERIFY","expected past(signal, depth) or stable(signal)")),
                }
            }
            ExprKind::Not(value) => Node::Not { operand: self.predicate(value)? },
            ExprKind::Binary(op,a,b) if matches!(op.as_str(),"&"|"|"|"^") =>
                Node::Binary { operator: op.clone(), left: self.predicate(a)?, right: self.predicate(b)?, sign_bit: None },
            ExprKind::Binary(op,a,b) if matches!(op.as_str(),"=="|"!="|"<"|"<="|">"|">=") => {
                let (left,right,data) = match (self.operand(a)?,self.operand(b)?) {
                    (Some((left,x)),Some((right,y))) => {
                        if x != y {
                            return Err(Error::new(e.at,"E_VERIFY",format!("incompatible observed types: {:?} {:?} and {:?} {:?}", x.ty,x.layout(),y.ty,y.layout())));
                        }
                        (left,right,x)
                    }
                    (None,Some((right,data))) => (self.literal(a,&data)?,right,data),
                    (Some((left,data)),None) => (left,self.literal(b,&data)?,data),
                    (None,None) => return Err(Error::new(e.at,"E_VERIFY","comparison needs at least one typed operand")),
                };
                if data.layout().is_some() && !matches!(op.as_str(),"=="|"!=") {
                    return Err(Error::new(e.at,"E_VERIFY","named data supports equality only"));
                }
                let sign_bit = match data.ty { Type::Sint(w) => Some(w-1), _ => None };
                Node::Binary { operator: op.clone(), left, right, sign_bit }
            }
            _ => return Err(Error::new(e.at,"E_VERIFY","expected bit logic, comparison, past or stable; bind other expressions to a hardware let")),
        };
        Ok(Some((self.push(node), Data::BIT)))
    }
}
