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
                | "bits"
                | "exact_div"
                | "bit_at"
                | "slice"
                | "cat"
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
        )
    }
}

pub(super) fn lex(source: &str) -> Result<Vec<Token<'_>>> {
    let mut tokens = vec![];
    let mut end = Span {
        line: 1,
        column: 1,
        end_column: 1,
    };
    for (row, line) in source.split('\n').enumerate() {
        let mut chars = line.char_indices().peekable();
        let mut column = 1;
        while let Some((start, ch)) = chars.next() {
            let rest = &line[start..];
            if rest.starts_with("//") {
                column += rest.chars().count();
                break;
            }
            if ch.is_whitespace() {
                column += 1;
                continue;
            }
            let number = ch.is_ascii_digit();
            if number || ch.is_ascii_alphabetic() || ch == '_' {
                while chars
                    .next_if(|(_, c)| c.is_ascii_alphanumeric() || *c == '_')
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
            if number
                && !text
                    .split('_')
                    .all(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()))
            {
                return Err(Error::new(
                    at,
                    "E_SYNTAX",
                    format!("invalid decimal integer '{text}'"),
                ));
            }
            tokens.push(Token { text, at });
            column = end_column;
        }
        end = Span {
            line: row + 1,
            column,
            end_column: column,
        };
    }
    tokens.push(Token { text: "", at: end });
    Ok(tokens)
}
