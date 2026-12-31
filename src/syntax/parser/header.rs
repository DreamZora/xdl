//! Parse only declaration metadata. Path resolution belongs to the project loader.
use super::{Parser, Token};
use crate::syntax::{lexer::lex_header, Header, Import, Member, Name};
use crate::{Error, Result};
use std::collections::HashSet;

pub fn header(source: &str) -> Result<Header> {
    let tokens = lex_header(source)?;
    let mut parser = Parser::new(&tokens);
    if parser.eat("library") {
        parser.library()
    } else {
        let (name, imports) = parser.module_header()?;
        Ok(Header::Module { name, imports })
    }
}

/// Index a module without parsing the body of an unreachable source.
pub fn module_name(source: &str) -> Result<Name> {
    let tokens = lex_header(source)?;
    Parser::new(&tokens).module_header().map(|(name, _)| name)
}

impl<'a> Parser<'a> {
    pub(super) fn module_header(&mut self) -> Result<(Name, Vec<Import>)> {
        let imports = if self.here().text == "import" {
            self.imports()?
        } else {
            Vec::new()
        };
        self.need("module")?;
        Ok((self.name()?, imports))
    }

    fn imports(&mut self) -> Result<Vec<Import>> {
        let mut imports = Vec::new();
        let mut names = HashSet::new();
        let mut paths = HashSet::new();
        let mut keys = HashSet::new();
        while self.eat("import") {
            let logical = self.tokens.get(1).is_none_or(|t| t.text != "from");
            let (name, path) = if logical {
                let (name, key) = self.logical_import()?;
                // A second alias cannot import the same logical key twice.
                unique(&mut keys, &key, "E_IMPORT")?;
                unique(&mut names, &name, "E_IMPORT")?;
                (name, key)
            } else {
                let name = self.name()?;
                unique(&mut names, &name, "E_IMPORT")?;
                let path = self.source_path("E_IMPORT")?;
                unique(&mut paths, &path, "E_IMPORT")?;
                if self.here().text == "as" {
                    return Err(Error::new(
                        self.here().at,
                        "E_IMPORT",
                        "only logical imports support an alias",
                    ));
                }
                (name, path)
            };
            imports.push(Import {
                name,
                path,
                logical,
            });
        }
        Ok(imports)
    }

    fn logical_import(&mut self) -> Result<(Name, Name)> {
        let mut segment = self.key_segment()?;
        let mut key = segment.name();
        while self.eat(".") {
            segment = self.key_segment()?;
            key.append_segment(&segment.name());
        }
        let local = if self.eat("as") {
            self.name()?
        } else if segment.reserved() {
            return Err(Error::new(
                segment.at,
                "E_NAME",
                format!(
                    "{} is reserved as a local name. Use 'as Alias' after the library key",
                    segment.text
                ),
            ));
        } else {
            segment.name()
        };
        Ok((local, key))
    }

    // Logical keys belong to the project, so only their local binding is
    // subject to Xumi's reserved-word rules.
    fn key_segment(&mut self) -> Result<Token<'a>> {
        if !self.here().identifier() {
            return Err(self.expected("E_NAME", "a library key segment"));
        }
        Ok(self.take())
    }

    fn library(&mut self) -> Result<Header> {
        let name = self.name()?;
        self.need("{")?;
        let mut members = Vec::new();
        let mut names = HashSet::new();
        let mut paths = HashSet::new();
        while !self.eat("}") {
            let public = self.eat("export");
            if !public && !self.eat("private") {
                return Err(self.expected("E_LIBRARY", "export, private or }"));
            }
            let name = self.name()?;
            unique(&mut names, &name, "E_LIBRARY")?;
            let path = self.source_path("E_LIBRARY")?;
            unique(&mut paths, &path, "E_LIBRARY")?;
            members.push(Member { name, path, public });
        }
        if !members.iter().any(|m| m.public) {
            return Err(Error::new(
                name.at,
                "E_LIBRARY",
                "expected at least one exported module",
            ));
        }
        if !self.here().text.is_empty() {
            return Err(self.expected("E_SYNTAX", "end of file"));
        }
        Ok(Header::Library { name, members })
    }

    fn source_path(&mut self, code: &'static str) -> Result<Name> {
        self.need("from")?;
        let token = self.here();
        let Some(text) = token
            .text
            .strip_prefix('"')
            .and_then(|s| s.strip_suffix('"'))
        else {
            return Err(self.expected(code, "a quoted relative .xum path"));
        };
        if text.starts_with('/')
            || text.contains(['\\', ':'])
            || text.chars().any(char::is_control)
            || !text.ends_with(".xum")
            || text.rsplit('/').next() == Some(".xum")
        {
            return Err(self.expected(code, "a relative .xum path using forward slashes"));
        }
        self.take();
        Ok(Name {
            text: text.into(),
            at: token.at,
        })
    }
}

fn unique(seen: &mut HashSet<String>, item: &Name, code: &'static str) -> Result<()> {
    if !seen.insert(item.text.clone()) {
        return Err(Error::new(
            item.at,
            code,
            format!("duplicate declaration of {}", item.text),
        ));
    }
    Ok(())
}
