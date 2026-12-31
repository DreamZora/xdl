//! Outlines include inactive branches. They can still be requested while the
//! document fails to elaborate; only the checked index may resolve a use.
use super::range;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::syntax::{self, Header, Token};
use xumi::Span;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) enum Role {
    Module,
    Alias,
    Import,
    Instance,
    Type,
    TypeParam,
    FunctionParam,
    Interface,
    Endpoint,
    Const,
    Param,
    ConstFn,
    Function,
    Argument,
    Let,
    Loop,
    Other,
}

pub(super) struct Decl {
    pub role: Role,
    kind: u8,
    owner: Option<usize>,
    pub block: Option<usize>,
}

pub(super) struct Word {
    pub at: Span,
    pub start: usize,
    pub end: usize,
}

pub(super) struct File {
    pub path: String,
    pub text: String,
    pub words: Vec<Word>,
    pub decls: BTreeMap<usize, Decl>,
}

impl File {
    pub fn new(path: &str, text: &str) -> Result<Self, String> {
        let mut tokens = syntax::lex(text).map_err(|e| format!("{}: {}", e.code, e.message))?;
        tokens.pop(); // lexer end marker
        let decls = declarations(text, &tokens);
        let words = tokens
            .into_iter()
            .map(|t| {
                let start = t.text.as_ptr() as usize - text.as_ptr() as usize;
                Word {
                    at: t.at,
                    start,
                    end: start + t.text.len(),
                }
            })
            .collect();
        Ok(Self {
            path: path.into(),
            text: text.into(),
            words,
            decls,
        })
    }

    pub fn word(&self, i: usize) -> &str {
        self.words.get(i).map_or("", |w| &self.text[w.start..w.end])
    }

    pub fn index(&self, at: Span) -> Option<usize> {
        self.words
            .binary_search_by_key(&(at.line, at.column), |w| (w.at.line, w.at.column))
            .ok()
    }

    pub fn declaration(&self, role: Role, name: &str) -> Option<usize> {
        self.decls
            .iter()
            .find_map(|(&i, d)| (d.role == role && self.word(i) == name).then_some(i))
    }

    pub fn span(&self, i: usize) -> Value {
        range(&self.text, self.words[i].at)
    }
}

fn declarations(text: &str, tokens: &[Token<'_>]) -> BTreeMap<usize, Decl> {
    use Role::*;
    let mut output = BTreeMap::new();
    let word = |i: usize| tokens.get(i).map_or("", |t| t.text);
    let mut first = 1;
    if let Ok(Header::Module { name, imports }) = syntax::header(text) {
        // Logical key segments can be reserved words. Only the local name
        // identified by the compiler's import parser declares a symbol.
        let find = |at: Span| {
            tokens.binary_search_by_key(&(at.line, at.column), |t| (t.at.line, t.at.column))
        };
        for import in imports {
            if let Ok(i) = find(import.name.at) {
                let role = if import.logical && word(i - 1) == "as" {
                    Alias
                } else {
                    Import
                };
                output.insert(
                    i,
                    Decl {
                        role,
                        kind: 3,
                        owner: None,
                        block: None,
                    },
                );
            }
        }
        if let Ok(i) = find(name.at) {
            first = i;
        }
    }
    let mut depth = 0usize;
    let mut module = None;
    let mut block = None;
    let mut block_type = "";
    let mut function_parameters = false;
    for (i, token) in tokens.iter().enumerate().skip(first) {
        let prev = word(i - 1);
        let prior = word(i.wrapping_sub(2));
        let next = word(i + 1);
        match token.text {
            "]" => function_parameters = false,
            "{" => {
                if depth == 1 && prior == "sync" {
                    block = Some(i - 1);
                }
                depth += 1;
            }
            "}" => {
                depth = depth.saturating_sub(1);
                if depth <= 1 {
                    block = None;
                    block_type = "";
                }
            }
            _ => {}
        }
        if !token.identifier() {
            continue;
        }
        let mut enters = false;
        let (role, kind) = match prev {
            "library" if i == 1 => (Other, 4),
            "module" if depth == 0 => (Module, 2),
            "export" | "private" if depth == 1 && word(0) == "library" => (Other, 2),
            "[" | "," if depth == 0 && next == ":" && word(i + 2) == "type" => (TypeParam, 26),
            "[" | ","
                if depth == 0 && next == ":" && matches!(word(i + 2), "pos" | "nat" | "bool") =>
            {
                (Param, 14)
            }
            "const" if token.text == "fn" && word(i + 2) == "(" => continue,
            "const" => (Const, 14),
            "domain" => (Other, 3),
            "channel" => (Other, 19),
            "inst" => (Instance, 19),
            "reg" | "port" | "sync_level" => (Other, 13),
            "let" => (Let, 13),
            "ram" | "rom" if next == ":" => (Other, 18),
            "in" if word(i.wrapping_sub(3)) == "for" && prior != "(" => continue,
            "in" | "out" => (Other, 8),
            "source" | "sink" if depth == 0 && next == ":" => (Endpoint, 8),
            "for" if depth >= 1 && next == "in" => (Loop, 14),
            "array" if depth == 1 && next == "[" => (Type, 18),
            "[" | "," if function_parameters && next == ":" && word(i + 2) == "type" => {
                (FunctionParam, 26)
            }
            "fn" if depth == 1 && matches!(next, "(" | "[") => {
                function_parameters = next == "[";
                enters = true;
                (if prior == "const" { ConstFn } else { Function }, 12)
            }
            "struct" | "enum" | "interface" if depth == 1 && next == "{" => {
                enters = true;
                match prev {
                    "struct" => (Type, 23),
                    "enum" => (Type, 10),
                    _ => (Interface, 11),
                }
            }
            "(" | "," if depth == 1 && block_type == "fn" && next == ":" => (Argument, 13),
            "{" | "," if depth == 2 && block_type == "struct" && next == ":" => (Other, 8),
            "{" | "," if depth == 2 && block_type == "enum" && matches!(next, "," | "}") => {
                (Other, 22)
            }
            _ => continue,
        };
        output.insert(
            i,
            Decl {
                role,
                kind,
                owner: module,
                block,
            },
        );
        if role == Module || prev == "library" {
            module = Some(i);
        }
        if enters {
            block_type = prev;
            block = Some(i);
        }
    }
    output
}

pub(crate) fn symbols(uri: &str, text: &str) -> Value {
    let Ok(file) = File::new(uri, text) else {
        return json!([]);
    };
    Value::Array(
        file.decls
            .iter()
            .map(|(&i, decl)| {
                let mut symbol = json!({"name":file.word(i),"kind":decl.kind,
            "location":{"uri":uri,"range":file.span(i)}});
                if let Some(owner) = decl.owner {
                    let mut name = file.word(owner).to_owned();
                    if let Some(block) = decl.block {
                        name.push('.');
                        name.push_str(file.word(block));
                    }
                    symbol["containerName"] = name.into();
                }
                symbol
            })
            .collect(),
    )
}
