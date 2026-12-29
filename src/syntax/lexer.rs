use crate::{Error, Result, Span};

#[derive(Clone, Copy, Debug)]
pub(super) struct Token<'s> {
    pub text: &'s str,
    pub at: Span,
}

impl Token<'_> {
    pub fn identifier(self) -> bool {
        matches!(
            self.text.as_bytes().first(),
            Some(b'a'..=b'z' | b'A'..=b'Z' | b'_')
        )
    }

    pub fn expression_builtin(self) -> bool {
        matches!(self.text, "bit_at" | "slice" | "cat")
    }

    pub fn reserved(self) -> bool {
        matches!(
            self.text,
            "module"
                | "inst"
                | "in"
                | "out"
                | "pos"
                | "where"
                | "const"
                | "domain"
                | "none"
                | "async"
                | "sync"
                | "rising"
                | "falling"
                | "both"
                | "reset"
                | "high"
                | "low"
                | "latch"
                | "follow"
                | "reg"
                | "let"
                | "state"
                | "step"
                | "if"
                | "else"
                | "comb"
                | "emit"
                | "next"
                | "drive"
                | "clock"
                | "bit"
                | "uint"
                | "async_sync"
                | "sync_level"
                | "ram"
                | "depth"
                | "port"
                | "read_old"
                | "read_new"
                | "read_now"
                | "write"
                | "channel"
                | "event_bridge"
                | "async_fifo"
                | "from"
                | "to"
                | "send"
                | "accept"
        ) || self.expression_builtin()
    }
}

pub(super) fn lex(source: &str) -> Result<Vec<Token<'_>>> {
    lex_until(source, |_| false)
}

/// Stop at the module name, even with comments between header tokens.
/// A library has no separate body, so its whole declaration must be checked.
pub(super) fn lex_header(source: &str) -> Result<Vec<Token<'_>>> {
    enum Next {
        Directive,
        Segment,
        ModuleName,
    }
    let mut next = Next::Directive;
    lex_until(source, |tokens| match tokens[0].text {
        "library" => false,
        "import" => {
            // A logical key can itself contain `module`. Contextual words
            // such as `import` and `as` can also be segment or alias names.
            next = match next {
                Next::ModuleName => return true,
                Next::Segment => Next::Directive,
                Next::Directive => match tokens[tokens.len() - 1].text {
                    "import" | "." | "as" => Next::Segment,
                    "module" => Next::ModuleName,
                    _ => Next::Directive,
                },
            };
            false
        }
        _ => tokens.len() == 2,
    })
}

// A visually separate statement must never disappear into a line comment.
// Check only characters we consume, so indexing still skips unreachable bodies.
fn check_break(c: char, line: usize, column: usize) -> Result<()> {
    if matches!(c, '\r' | '\u{85}' | '\u{2028}' | '\u{2029}') {
        return Err(Error::new(
            Span {
                line,
                column,
                end_column: column + 1,
            },
            "E_SYNTAX",
            format!("ambiguous line break U+{:04X}. Use LF or CRLF", c as u32),
        ));
    }
    Ok(())
}

fn lex_until(
    source: &str,
    mut stop_after: impl FnMut(&[Token<'_>]) -> bool,
) -> Result<Vec<Token<'_>>> {
    let mut tokens = vec![];
    let mut end = Span {
        line: 1,
        column: 1,
        end_column: 1,
    };
    'lines: for (row, raw) in source.split_inclusive('\n').enumerate() {
        let line = match raw.strip_suffix('\n') {
            Some(s) => s.strip_suffix('\r').unwrap_or(s),
            None => raw,
        };
        let mut chars = line.char_indices().peekable();
        let mut column = 1;
        while let Some((start, ch)) = chars.next() {
            let rest = &line[start..];
            if rest.starts_with("//") {
                for c in rest.chars() {
                    check_break(c, row + 1, column)?;
                    column += 1;
                }
                break;
            }
            if ch.is_whitespace() {
                check_break(ch, row + 1, column)?;
                column += 1;
                continue;
            }
            // Keep adjacent digits, decimal points and units together. The
            // parser decides whether this position requires a bare integer.
            let number = ch.is_ascii_digit();
            if ch == '"' {
                // Paths admit spaces and Unicode, but never escapes or newlines.
                for (offset, (_, c)) in chars.by_ref().enumerate() {
                    if c == '"' {
                        break;
                    }
                    check_break(c, row + 1, column + 1 + offset)?;
                }
            } else if number || ch.is_ascii_alphabetic() || ch == '_' || ch == '$' {
                // Keep the sigil in the call's span. A prefixed token is
                // never an identifier, even in a declaration or library key.
                while chars
                    .next_if(|(_, c)| {
                        c.is_ascii_alphanumeric() || *c == '_' || (number && *c == '.')
                    })
                    .is_some()
                {}
            } else if matches!(
                rest.as_bytes(),
                [b'+' | b'-', b'%', ..] | [b'+', b'&', ..] | [b'=' | b'!' | b'<' | b'>', b'=', ..]
            ) {
                chars.next();
            }
            let stop = chars.peek().map_or(line.len(), |(i, _)| *i);
            let text = &line[start..stop];
            let end_column = column + text.chars().count();
            let at = Span {
                line: row + 1,
                column,
                end_column,
            };
            tokens.push(Token { text, at });
            column = end_column;
            if stop_after(&tokens) {
                end = Span { column, ..at };
                break 'lines;
            }
        }
        end = if raw.ends_with('\n') {
            Span {
                line: row + 2,
                column: 1,
                end_column: 1,
            }
        } else {
            Span {
                line: row + 1,
                column,
                end_column: column,
            }
        };
    }
    tokens.push(Token { text: "", at: end });
    Ok(tokens)
}
