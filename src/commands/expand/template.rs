use super::expr::{decimal, name, Expr, Scope};
use super::{Generated, Parameters, Template, Value, MAX_WORK};
use std::fmt::Write;

enum Part<'a> {
    Text(&'a str),
    Number(Expr<'a>),
}

enum Statement<'a> {
    Text(Vec<Part<'a>>),
    Loop(&'a str, Expr<'a>, Block<'a>),
    If(Expr<'a>, Block<'a>, Block<'a>),
    Require(&'a str, Expr<'a>),
}

type Block<'a> = Vec<(usize, Statement<'a>)>;

struct Parser<'a> {
    lines: Vec<&'a str>,
    line: usize,
    overrides: &'a Parameters,
    scope: Scope<'a>,
}

fn code(line: &str) -> &str {
    line.split_once("//").map_or(line, |(code, _)| code)
}

impl<'a> Parser<'a> {
    fn parameter(&mut self, declaration: &'a str) -> Result<(), String> {
        let (name_and_size, default) = match declaration.split_once('=') {
            Some((key, n)) => (key, Some(Value::Scalar(decimal(n.trim())?))),
            None => (declaration, None),
        };
        let (key, size) = match name_and_size.trim().split_once('[') {
            Some((key, size)) => {
                let size = size
                    .strip_suffix(']')
                    .ok_or("E_PARAM: expected NAME[COUNT]")?;
                let len = Expr::parse(size, &self.scope, false)?.eval(&self.scope)?;
                if default.is_some() || !(1..=4096).contains(&len) {
                    return Err("E_PARAM: expected a required column of 1..4096 elements".into());
                }
                (key.trim(), Some(len as usize))
            }
            None => (name_and_size.trim(), None),
        };
        if !name(key) || self.scope.params.contains_key(key) || self.scope.params.len() >= 64 {
            return Err("E_PARAM: expected up to 64 unique parameters before the body".into());
        }
        let value = self
            .overrides
            .get(key)
            .cloned()
            .or(default)
            .ok_or_else(|| format!("E_PARAM: missing required parameter {key}"))?;
        match (size, &value) {
            (Some(n), Value::Column(values)) if values.len() == n => (),
            (Some(n), _) => return Err(format!("E_PARAM: expected {key} to have {n} elements")),
            (None, Value::Column(_)) => {
                return Err(format!("E_PARAM: expected a scalar for {key}"))
            }
            (None, Value::Scalar(_)) => (),
        }
        self.scope.params.insert(key.to_owned(), value);
        Ok(())
    }

    fn at(&self, token: &str) -> bool {
        self.lines
            .get(self.line)
            .is_some_and(|s| code(s).trim() == token)
    }

    fn block(&mut self, depth: u8) -> Result<Block<'a>, String> {
        if depth > 16 || self.scope.axes.len() > 8 {
            return Err("E_QUOTA: at most 16 nested blocks and 8 dimensions".into());
        }
        let mut started = false;
        let mut result = Vec::new();
        while let Some(&raw) = self.lines.get(self.line) {
            let command = code(raw).trim();
            if matches!(command, "#end" | "#else") {
                break;
            }
            self.line += 1;
            let line = self.line;
            let (kind, arg) = command
                .split_once(char::is_whitespace)
                .unwrap_or((command, ""));
            let item = match kind {
                "#param" => {
                    if depth != 0 || started {
                        return Err(
                            "E_PARAM: expected up to 64 unique parameters before the body".into(),
                        );
                    }
                    self.parameter(arg)?;
                    continue;
                }
                "#require" => Statement::Require(arg, Expr::parse(arg, &self.scope, true)?),
                "#for" => {
                    let expected = "E_TEMPLATE: expected #for NAME in COUNT";
                    let (axis, tail) =
                        arg.trim().split_once(char::is_whitespace).ok_or(expected)?;
                    let (token, count) = tail
                        .trim()
                        .split_once(char::is_whitespace)
                        .ok_or(expected)?;
                    if token != "in" {
                        return Err(expected.into());
                    }
                    if !name(axis)
                        || self.scope.get(axis).is_some()
                        || self.scope.params.contains_key(axis)
                    {
                        return Err(format!("E_STATIC: invalid or shadowed coordinate {axis:?}"));
                    }
                    let bound = Expr::parse(count, &self.scope, false)?;
                    self.scope.axes.push((axis, 0, 0));
                    let body = self.block(depth + 1)?;
                    self.scope.axes.pop();
                    self.end(line)?;
                    Statement::Loop(axis, bound, body)
                }
                "#if" => {
                    let test = Expr::parse(arg, &self.scope, true)?;
                    let yes = self.block(depth + 1)?;
                    let no = if self.at("#else") {
                        self.line += 1;
                        self.block(depth + 1)?
                    } else {
                        Vec::new()
                    };
                    self.end(line)?;
                    Statement::If(test, yes, no)
                }
                _ if command.starts_with('#') && !command.starts_with("##") => {
                    return Err(format!("E_TEMPLATE: unsupported directive {command:?}"))
                }
                _ => {
                    let mut parts = Vec::new();
                    let mut rest = code(raw);
                    if command.starts_with("##") {
                        let indent = rest.len() - rest.trim_start().len();
                        parts.push(Part::Text(&rest[..indent]));
                        rest = &rest[indent + 1..];
                    }
                    while let Some((prefix, tail)) = rest.split_once("${") {
                        let (text, suffix) = tail
                            .split_once('}')
                            .ok_or("E_TEMPLATE: malformed interpolation")?;
                        if text.contains('{') {
                            return Err("E_TEMPLATE: malformed interpolation".into());
                        }
                        parts.push(Part::Text(prefix));
                        parts.push(Part::Number(Expr::parse(text, &self.scope, false)?));
                        rest = suffix;
                    }
                    // Preserve the remainder including the original comment.
                    parts.push(Part::Text(&raw[code(raw).len() - rest.len()..]));
                    Statement::Text(parts)
                }
            };
            started |= !command.is_empty();
            result.push((line, item));
        }
        Ok(result)
    }

    fn end(&mut self, line: usize) -> Result<(), String> {
        if !self.at("#end") {
            return Err(format!("E_TEMPLATE: expected #end for line {line}"));
        }
        self.line += 1;
        Ok(())
    }
}

struct Renderer<'a> {
    result: Generated,
    scope: Scope<'a>,
    remaining: usize,
    line: usize,
}

impl<'a> Renderer<'a> {
    fn charge(&mut self, n: usize) -> Result<(), String> {
        self.remaining = self
            .remaining
            .checked_sub(n)
            .ok_or_else(|| format!("E_QUOTA: exceeded {MAX_WORK} statements and iterations"))?;
        Ok(())
    }

    fn block(&mut self, block: &Block<'a>) -> Result<(), String> {
        for (line, item) in block {
            self.line = *line;
            self.charge(1)?;
            match item {
                Statement::Require(condition, test) => {
                    if test.eval(&self.scope)? == 0 {
                        return Err(format!("E_REQUIRE: expected {condition}"));
                    }
                }
                Statement::Loop(axis, bound, body) => {
                    let size = bound.eval(&self.scope)?;
                    if size == 0 {
                        return Err("E_STATIC: expected a positive static integer, got 0".into());
                    }
                    if size > 4096 {
                        return Err(format!("E_QUOTA: dimension {axis} exceeds 4096"));
                    }
                    self.charge(size as usize)?;
                    for i in 0..size {
                        self.scope.axes.push((axis, i, size));
                        self.block(body)?;
                        self.scope.axes.pop();
                    }
                }
                Statement::If(test, yes, no) => {
                    self.block(if test.eval(&self.scope)? != 0 {
                        yes
                    } else {
                        no
                    })?;
                }
                Statement::Text(parts) => {
                    let mut text = String::new();
                    for part in parts {
                        match part {
                            Part::Text(s) => text.push_str(s),
                            Part::Number(expr) => {
                                write!(text, "{}", expr.eval(&self.scope)?).unwrap()
                            }
                        }
                    }
                    text.push('\n');
                    let axes = self.scope.axes.iter().map(|a| a.0.to_string()).collect();
                    let point = self.scope.axes.iter().map(|a| a.1).collect();
                    self.result
                        .emit(*line, format!("line_{line}"), Some(axes), point, &text)?;
                }
            }
        }
        Ok(())
    }
}

pub(super) fn render(input: &Template, overrides: &Parameters) -> Result<Generated, String> {
    let mut parser = Parser {
        lines: input.text.split_terminator('\n').collect(),
        line: 0,
        overrides,
        scope: Scope::default(),
    };
    let path = &input.name;
    let body = parser
        .block(0)
        .map_err(|e| format!("{path}:{}: {e}", parser.line.max(1)))?;
    if parser.line < parser.lines.len() {
        return Err(format!(
            "{path}:{}: E_TEMPLATE: unexpected #else or #end",
            parser.line + 1
        ));
    }
    for key in overrides.keys() {
        if !parser.scope.params.contains_key(key) {
            return Err(format!("{path}:1: E_PARAM: unknown parameter {key:?}"));
        }
    }
    let mut renderer = Renderer {
        result: Generated::new(input, Some(parser.scope.params.clone())),
        scope: parser.scope,
        remaining: MAX_WORK,
        line: 1,
    };
    renderer.block(&body).map_err(|e| {
        let point: Vec<_> = renderer
            .scope
            .axes
            .iter()
            .map(|&(key, value, _)| format!("{key}={value}"))
            .collect();
        format!("{path}:{}: {e} [{}]", renderer.line, point.join(", "))
    })?;
    if renderer.result.text.is_empty() {
        return Err(format!(
            "{path}:{}: E_TEMPLATE: expansion is empty",
            renderer.line
        ));
    }
    Ok(renderer.result)
}
