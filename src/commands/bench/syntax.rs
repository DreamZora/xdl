//! The opt-in test language lowers directly to the same v2 input as --plan.
//! No DUT expressions are evaluated here. Pin binding, widths, scheduling,
//! feedback, scoreboards and reduction must all go through the plan binder.
use std::collections::BTreeSet;
use toml::{Table, Value};
use xumi::syntax::{lex, Token};
use xumi::Span;

#[cfg(test)]
mod tests;

type Result<T> = std::result::Result<T, String>;

pub(super) fn parse(text: &str) -> Result<Table> {
    let tokens = lex(text).map_err(|e| at(e.at, e.message))?;
    Parser { tokens: &tokens }.file()
}

fn at(span: Span, message: impl std::fmt::Display) -> String {
    format!("{}:{}: {message}", span.line, span.column)
}

fn put(table: &mut Table, key: &str, value: Value, span: Span) -> Result<()> {
    if table.contains_key(key) {
        return Err(at(span, format!("duplicate {key}")));
    }
    table.insert(key.to_owned(), value);
    Ok(())
}

struct Parser<'a> {
    // Like the Xumi parser, leave the lexer's EOF sentinel in place.
    tokens: &'a [Token<'a>],
}

impl<'a> Parser<'a> {
    fn here(&self) -> Token<'a> {
        self.tokens[0]
    }

    fn take(&mut self) -> Result<Token<'a>> {
        let token = self.here();
        if token.text.is_empty() {
            return Err(at(token.at, "unexpected end of test"));
        }
        self.tokens = &self.tokens[1..];
        Ok(token)
    }

    fn eat(&mut self, text: &str) -> bool {
        if self.here().text != text {
            return false;
        }
        self.tokens = &self.tokens[1..];
        true
    }

    fn need(&mut self, text: &str) -> Result<()> {
        if !self.eat(text) {
            let token = self.here();
            return Err(at(
                token.at,
                format!("expected {text}, got {:?}", token.text),
            ));
        }
        Ok(())
    }

    fn name(&mut self) -> Result<&'a str> {
        let name = self.take()?;
        if !name.identifier() {
            return Err(at(name.at, "expected an identifier"));
        }
        Ok(name.text)
    }

    fn number(&mut self) -> Result<String> {
        let token = self.take()?;
        if !token
            .text
            .split('_')
            .all(|part| !part.is_empty() && part.bytes().all(|c| c.is_ascii_digit()))
        {
            return Err(at(token.at, "expected an unsigned decimal integer"));
        }
        Ok(token.text.replace('_', ""))
    }

    fn count(&mut self) -> Result<Value> {
        let span = self.here().at;
        self.number()?
            .parse()
            .map(Value::Integer)
            .map_err(|_| at(span, "count exceeds the plan integer range"))
    }

    fn literal(&mut self) -> Result<Value> {
        // Large pin values use the plan's decimal-string representation.
        let number = self.number()?;
        Ok(number
            .parse()
            .map(Value::Integer)
            .unwrap_or(Value::String(number)))
    }

    fn edge(&mut self) -> Result<Value> {
        let edge = self.take()?;
        if !matches!(edge.text, "rising" | "falling") {
            return Err(at(edge.at, "expected rising or falling"));
        }
        self.need("(")?;
        let clock = self.name()?;
        self.need(")")?;
        Ok(format!("{}({clock})", edge.text).into())
    }

    fn pin(&mut self, feedback: bool) -> Result<String> {
        let point = self.take()?;
        if feedback {
            if point.text != "prev" {
                return Err(at(point.at, "drive feedback requires prev.PIN"));
            }
        } else if !matches!(point.text, "in" | "before" | "after") {
            return Err(at(point.at, "expected in.PIN, before.PIN or after.PIN"));
        }
        self.need(".")?;
        Ok(format!("{}.{}", point.text, self.name()?))
    }

    // Conditions are conjunctions. Accept repeated 'expect' statements,
    // but never let a second occurrence override an earlier comparison.
    fn comparisons(
        &mut self,
        mut pin: String,
        mut span: Span,
        feedback: bool,
        table: &mut Table,
    ) -> Result<()> {
        loop {
            self.need("==")?;
            put(table, &pin, self.literal()?, span)?;
            if !self.eat("&") {
                return Ok(());
            }
            span = self.here().at;
            pin = self.pin(feedback)?;
        }
    }

    fn condition(&mut self) -> Result<Value> {
        let mut table = Table::new();
        let span = self.here().at;
        let pin = self.pin(false)?;
        self.comparisons(pin, span, false, &mut table)?;
        Ok(table.into())
    }

    fn list(
        &mut self,
        open: &str,
        close: &str,
        mut item: impl FnMut(&mut Self) -> Result<Value>,
    ) -> Result<Value> {
        self.need(open)?;
        let mut values = vec![item(self)?];
        while self.eat(",") {
            values.push(item(self)?);
        }
        self.need(close)?;
        Ok(Value::Array(values))
    }

    fn pins(&mut self) -> Result<Value> {
        self.list("(", ")", |p| p.pin(false).map(Value::String))
    }

    fn driver(&mut self, depth: usize) -> Result<Value> {
        let token = self.here();
        if depth > 16 {
            return Err(at(token.at, "drive nesting exceeds 16"));
        }
        if token.text.starts_with(|ch: char| ch.is_ascii_digit()) {
            return self.literal();
        }
        let mut drive = Table::new();
        if self.eat("choose") || self.eat("range") {
            let args = self.list("(", ")", Self::literal)?;
            drive.insert(token.text.into(), args);
        } else {
            let pin = self.pin(true)?;
            if self.here().text != "==" {
                return Ok(Value::String(pin));
            }
            let mut test = Table::new();
            self.comparisons(pin, token.at, true, &mut test)?;
            self.need("?")?;
            drive.insert("when".into(), test.into());
            drive.insert("then".into(), self.driver(depth + 1)?);
            self.need(":")?;
            drive.insert("else".into(), self.driver(depth + 1)?);
        }
        Ok(drive.into())
    }

    fn clock(&mut self) -> Result<Value> {
        let mut clock = Table::new();
        for field in ["period", "high"] {
            self.need(field)?;
            clock.insert(field.into(), self.count()?);
        }
        if self.eat("first") {
            clock.insert("first".into(), self.count()?);
        }
        Ok(clock.into())
    }

    fn assign(&mut self, drive: &mut Table, span: Span) -> Result<()> {
        let name = self.name()?;
        self.need("=")?;
        put(drive, name, self.driver(0)?, span)
    }

    fn group(&mut self) -> Result<Value> {
        let mut drive = Table::new();
        self.need("{")?;
        while !self.eat("}") {
            let at = self.here().at;
            self.need("drive")?;
            self.assign(&mut drive, at)?;
        }
        Ok(drive.into())
    }

    fn phase(&mut self) -> Result<Value> {
        let mut phase = Table::new();
        phase.insert("ticks".into(), self.count()?);
        let mut drive = Table::new();
        let mut expect = Table::new();
        let mut stop = BTreeSet::new();
        let mut drivers = Vec::new();
        self.need("{")?;
        while !self.eat("}") {
            let field = self.take()?;
            match field.text {
                "drive" => self.assign(&mut drive, field.at)?,
                "use" => drivers.push(Value::from(self.name()?)),
                "expect" => {
                    let span = self.here().at;
                    let pin = self.pin(false)?;
                    self.comparisons(pin, span, false, &mut expect)?;
                }
                "stop" => {
                    let name = self.name()?;
                    if !stop.insert(name) {
                        return Err(at(field.at, format!("duplicate stop {name}")));
                    }
                }
                "on" => put(&mut phase, "on", self.edge()?, field.at)?,
                "until" => put(&mut phase, "until", self.condition()?, field.at)?,
                _ => {
                    return Err(at(
                        field.at,
                        "expected drive, use, stop, on, expect or until",
                    ))
                }
            }
        }
        if !drive.is_empty() {
            phase.insert("drive".into(), drive.into());
        }
        if !drivers.is_empty() {
            phase.insert("use".into(), Value::Array(drivers));
        }
        if !expect.is_empty() {
            phase.insert("expect".into(), expect.into());
        }
        if !stop.is_empty() {
            phase.insert(
                "stop".into(),
                Value::Array(stop.into_iter().map(Value::from).collect()),
            );
        }
        Ok(phase.into())
    }

    fn rule(&mut self, kind: &str, name: &str) -> Result<Value> {
        let mut rule = Table::new();
        rule.insert("name".into(), name.into());
        self.need("{")?;
        while !self.eat("}") {
            let field = self.take()?;
            let value = match (kind, field.text) {
                ("score", "accept" | "deliver") => {
                    let (pins, edge) = if field.text == "accept" {
                        ("expected", "accept_on")
                    } else {
                        ("actual", "deliver_on")
                    };
                    put(&mut rule, pins, self.pins()?, field.at)?;
                    self.need("on")?;
                    put(&mut rule, edge, self.edge()?, field.at)?;
                    self.need("when")?;
                    self.condition()?
                }
                ("score", "cancel") | ("cross", "when") => self.condition()?,
                ("score", "timeout") => self.count()?,
                ("score", "order") => {
                    let order = self.take()?;
                    if !matches!(order.text, "fifo" | "id" | "any") {
                        return Err(at(order.at, "expected fifo, id or any"));
                    }
                    order.text.into()
                }
                ("cross", "on") => self.edge()?,
                ("cross", "axes") => self.pins()?,
                ("cross", "bins") => self.list("[", "]", |p| p.list("(", ")", Self::literal))?,
                _ => {
                    return Err(at(
                        field.at,
                        format!("unknown {kind} field {:?}", field.text),
                    ))
                }
            };
            put(&mut rule, field.text, value, field.at)?;
        }
        Ok(rule.into())
    }

    fn file(mut self) -> Result<Table> {
        let mut plan = Table::new();
        plan.insert("version".into(), 2.into());
        let mut clocks = Table::new();
        let mut drivers = Table::new();
        let mut phases = vec![];
        let mut scores = vec![];
        let mut crosses = vec![];
        let mut names = BTreeSet::new();
        while !self.here().text.is_empty() {
            let field = self.take()?;
            match field.text {
                "seed" => put(&mut plan, "seed", self.count()?, field.at)?,
                "trace" => {
                    let value = self.take()?;
                    let flag = value
                        .text
                        .parse::<bool>()
                        .map_err(|_| at(value.at, "expected true or false"))?;
                    put(&mut plan, "trace", flag.into(), field.at)?;
                }
                "clock" => {
                    let name = self.name()?;
                    put(&mut clocks, name, self.clock()?, field.at)?;
                }
                "driver" => {
                    let name = self.name()?;
                    put(&mut drivers, name, self.group()?, field.at)?;
                }
                "phase" => phases.push(self.phase()?),
                "score" | "cross" => {
                    let name = self.name()?;
                    if !names.insert((field.text, name)) {
                        return Err(at(field.at, format!("duplicate {} {name}", field.text)));
                    }
                    let rule = self.rule(field.text, name)?;
                    if field.text == "score" {
                        scores.push(rule);
                    } else {
                        crosses.push(rule);
                    }
                }
                _ => {
                    return Err(at(
                        field.at,
                        "expected seed, trace, clock, driver, phase, score or cross",
                    ))
                }
            }
        }
        plan.entry("seed").or_insert(0.into());
        plan.entry("trace").or_insert(false.into());
        plan.insert("clock".into(), clocks.into());
        plan.insert("phase".into(), phases.into());
        if !drivers.is_empty() {
            plan.insert("driver".into(), drivers.into());
        }
        if !scores.is_empty() {
            plan.insert("score".into(), scores.into());
        }
        if !crosses.is_empty() {
            plan.insert("cross".into(), crosses.into());
        }
        Ok(plan)
    }
}
