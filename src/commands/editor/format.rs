//! Layout shares the compiler's lexer. Keep line endings, comment bodies and
//! every token intact, including the adjacency required by the arrow parser.
use super::{offset, operand_after, LIMIT};
use serde_json::{json, Value};
use std::fs;
use std::io::{self, Write};
#[cfg(unix)]
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::Path;
use std::process::ExitCode;
use xumi::syntax::{lex, Token};

fn needs_space(before: &[Token<'_>], next: Token<'_>, ternary: bool) -> bool {
    let mut prior = before.iter().rev();
    let Some(prev) = prior.next() else {
        return false;
    };
    let left = prev.text;
    let right = next.text;
    if matches!(left, "(" | "[" | "." | "@" | "!") || matches!(right, ")" | "]" | "," | ".") {
        return false;
    }
    if right == ":" {
        return ternary;
    }
    if matches!(right, "(" | "[") {
        return left != "]" && !prev.identifier() && !left.starts_with('$');
    }
    if left == "-" && right == ">" {
        return prev.at.end_column != next.at.column;
    }
    if matches!(left, "-" | "+") && right.as_bytes()[0].is_ascii_digit() {
        let context = prior.next().map(|t| t.text);
        if matches!(context, Some("min" | "max")) {
            let unit =
                right.trim_start_matches(|c: char| c.is_ascii_digit() || matches!(c, '_' | '.'));
            if !unit.is_empty() && unit.bytes().all(|c| c.is_ascii_alphabetic()) {
                return false;
            }
        }
        // "return" is contextual; e.g. 'let n = return - 1' is subtraction.
        if left == "-" && right.bytes().all(|c| c.is_ascii_digit() || c == b'_') {
            let unary = context.is_none_or(operand_after)
                || (context == Some("return")
                    && prior.next().is_none_or(|t| !operand_after(t.text)));
            return !unary;
        }
    }
    true
}

fn layout(text: &str, indent: &str, limit: usize) -> Result<String, String> {
    let mut output = String::with_capacity(text.len());
    let mut chars = 0;
    let mut stack = Vec::new();
    let mut pending = 0usize;
    for (row, raw) in text.split_inclusive('\n').enumerate() {
        let number = row + 1;
        let line = raw
            .strip_suffix("\r\n")
            .or_else(|| raw.strip_suffix('\n'))
            .unwrap_or(raw);
        if line.bytes().any(|b| matches!(b, 0..=8 | 13..=31)) {
            return Err(format!(
                "line {number}: unexpected control character; use LF or CRLF"
            ));
        }
        let tokens = lex(line).map_err(|e| format!("line {number}: {}", e.message))?;
        let words = &tokens[..tokens.len() - 1];
        // The lexer skips comments, but a quoted path may itself contain //.
        let tail = words.last().map_or(0, |word| word.at.end_column - 1);
        let comment = line
            .char_indices()
            .nth(tail)
            .map_or("", |(i, _)| line[i..].trim_start());
        let mut depth = stack.len();
        let start = output.len();
        if words
            .first()
            .is_some_and(|t| matches!(t.text, ")" | "]" | "}"))
        {
            depth = depth.saturating_sub(1);
        }
        if !words.is_empty() || !comment.is_empty() {
            output.push_str(&indent.repeat(depth));
        }
        for (i, &word) in words.iter().enumerate() {
            if needs_space(&words[..i], word, pending != 0) {
                output.push(' ');
            }
            output.push_str(word.text);
            match word.text {
                "(" => stack.push(")"),
                "[" => stack.push("]"),
                "{" => stack.push("}"),
                ")" | "]" | "}" if stack.pop() != Some(word.text) => {
                    return Err(format!("line {number}: unexpected {}", word.text));
                }
                "?" => pending += 1,
                ":" => pending = pending.saturating_sub(1),
                s if s.starts_with('"') && (s.len() < 2 || !s.ends_with('"')) => {
                    return Err(format!("line {number}: unclosed quote"));
                }
                _ => {}
            }
            if stack.len() > 256 {
                return Err(format!("line {number}: nesting exceeds 256"));
            }
        }
        if !comment.is_empty() {
            if !words.is_empty() {
                output.push(' ');
            }
            output.push_str(comment);
        }
        let again = lex(&output[start..]).map_err(|e| e.message)?;
        if !again
            .iter()
            .map(|t| t.text)
            .eq(tokens.iter().map(|t| t.text))
        {
            return Err(format!("line {number}: layout would change tokens"));
        }
        output.push_str(&raw[line.len()..]);
        chars += output[start..].chars().count();
        if chars > limit {
            return Err("formatted document exceeds the editor limit".into());
        }
    }
    if let Some(close) = stack.last() {
        return Err(format!("expected {close} at end of file"));
    }
    Ok(output)
}

// Both strings have the same line boundaries. Leave the EOL following the
// selected lines to the client, including its CR when the document uses CRLF.
fn lines(text: &str, first: usize, last: usize) -> &str {
    let mut breaks = text.match_indices('\n');
    let start = if first == 0 {
        0
    } else {
        breaks.nth(first - 1).unwrap().0 + 1
    };
    let end = breaks.nth(last - first).map_or(text.len(), |(i, _)| i);
    text[start..end].trim_end_matches('\r')
}

pub(super) fn edits(text: &str, params: &Value, range: bool) -> Result<Value, String> {
    let options = &params["options"];
    let size = options["tabSize"]
        .as_u64()
        .filter(|n| (1..=16).contains(n))
        .ok_or("expected tabSize 1..16")?;
    let indent = match options["insertSpaces"].as_bool() {
        Some(true) => " ".repeat(size as usize),
        Some(false) => "\t".into(),
        None => return Err("expected boolean insertSpaces".into()),
    };
    let (first, last) = if range {
        let span = &params["range"];
        let a = offset(text, &span["start"])?;
        let b = offset(text, &span["end"])?;
        if a > b {
            return Err("reversed range".into());
        }
        if a == b {
            return Ok(json!([]));
        }
        // A half-open selection ending at the next line's start excludes it.
        let first = span["start"]["line"].as_u64().unwrap() as usize;
        let last = span["end"]["line"].as_u64().unwrap() as usize;
        (first, last - usize::from(span["end"]["character"] == 0))
    } else {
        (0, text.matches('\n').count())
    };
    let formatted = layout(text, &indent, LIMIT)?;
    let old = lines(text, first, last);
    let new = lines(&formatted, first, last);
    if old == new {
        return Ok(json!([]));
    }
    let column = old.rsplit('\n').next().unwrap().encode_utf16().count();
    Ok(json!([{"range":{"start":{"line":first,"character":0},
                        "end":{"line":last,"character":column}}, "newText":new}]))
}

fn metadata(path: &Path) -> io::Result<fs::Metadata> {
    let info = fs::symlink_metadata(path)?;
    #[cfg(unix)]
    let linked = info.nlink() != 1;
    #[cfg(not(unix))]
    let linked = false;
    if !info.is_file() || linked {
        return Err(io::Error::other(
            "--write needs a regular file without links",
        ));
    }
    Ok(info)
}

fn replace(path: &Path, info: &fs::Metadata, original: &str, formatted: &str) -> io::Result<()> {
    if info.permissions().readonly() {
        return Err(io::Error::other("read-only source"));
    }
    // Permission to rename within a directory doesn't imply write permission.
    fs::OpenOptions::new().write(true).open(path)?;
    let temp = path.with_file_name(format!(".xumi-fmt-{}", std::process::id()));
    let mut options = fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    options.mode(0o600);
    let mut file = options.open(&temp)?;
    let result = (|| {
        file.write_all(formatted.as_bytes())?;
        #[cfg(unix)]
        file.set_permissions(fs::Permissions::from_mode(info.mode() & 0o777))?;
        file.sync_all()?;
        drop(file);
        let now = metadata(path)?;
        #[cfg(unix)]
        let changed = now.ino() != info.ino()
            || now.dev() != info.dev()
            || now.ctime() != info.ctime()
            || now.ctime_nsec() != info.ctime_nsec();
        #[cfg(not(unix))]
        let changed = now.created()? != info.created()?;
        if changed
            || now.modified()? != info.modified()?
            || now.permissions() != info.permissions()
            || fs::read(path)? != original.as_bytes()
        {
            return Err(io::Error::other("source changed while formatting"));
        }
        fs::rename(&temp, path)
    })();
    if result.is_err() {
        fs::remove_file(temp)?;
    }
    result
}

pub(super) fn run(
    file: &str,
    check: bool,
    write: bool,
    validate: impl Fn(&Path, &str) -> Result<(), String>,
) -> Result<ExitCode, String> {
    let error = |e: io::Error| format!("{file}: {e}");
    let mut path = Path::new(file).to_owned();
    let info = if write {
        if !matches!(
            path.extension().and_then(|s| s.to_str()),
            Some("xum" | "xumt")
        ) {
            return Err("--write needs a named .xum or .xumt source".into());
        }
        let abs = std::path::absolute(&path).map_err(error)?;
        path = abs
            .parent()
            .unwrap()
            .canonicalize()
            .map_err(error)?
            .join(abs.file_name().unwrap());
        Some(metadata(&path).map_err(error)?)
    } else {
        None
    };
    let text = if file == "-" {
        io::read_to_string(io::stdin().lock())
    } else {
        fs::read_to_string(&path)
    }
    .map_err(error)?;
    let formatted = layout(&text, "    ", usize::MAX)?;
    if let Some(info) = info {
        validate(&path, &text)?;
        if formatted != text {
            if layout(&formatted, "    ", usize::MAX)? != formatted {
                return Err("layout is not idempotent".into());
            }
            validate(&path, &formatted)?;
            replace(&path, &info, &text, &formatted).map_err(error)?;
        }
    } else if check {
        return Ok(ExitCode::from(u8::from(text != formatted)));
    } else {
        io::stdout()
            .write_all(formatted.as_bytes())
            .map_err(error)?;
    }
    Ok(ExitCode::SUCCESS)
}
