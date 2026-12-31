//! Resolve operations in the original checked graph; edit exact token spans,
//! never occurrences of a spelling. A generated call can have many owners.
use super::{File, Index, Role, Site, LIMIT};
use crate::commands::editor::edit::diagnostic;
use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};
use xumi::project::Build;
use xumi::syntax::{self, Binding, Instance, Module, Name};

type Texts = BTreeMap<String, String>;

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum Action {
    Parameter {
        instance: String,
        name: String,
        value: String,
    },
    Default {
        module: String,
        name: String,
        value: String,
    },
    AddInput {
        module: String,
        name: String,
        #[serde(rename = "type")]
        ty: String,
        bindings: Texts,
    },
    ReplaceInput {
        module: String,
        name: String,
        #[serde(rename = "type")]
        ty: String,
        bindings: Texts,
    },
    Bind {
        instance: String,
        name: String,
        value: String,
    },
    Next {
        module: String,
        name: String,
        value: String,
        #[serde(rename = "let")]
        local: Option<String>,
    },
    Drive {
        module: String,
        name: String,
        value: String,
        #[serde(rename = "let")]
        local: Option<String>,
    },
}

struct Caller {
    target: usize,
    site: Site,
}

struct Tree {
    index: Index,
    modules: BTreeMap<usize, Module>,
    callers: BTreeMap<String, Caller>,
}

impl Tree {
    fn new(sources: &Texts, build: &Build) -> Result<Self, String> {
        let index = Index::new(sources, &[build])?;
        let graph = &index.graphs[0];
        let mut modules = BTreeMap::new();
        let mut callers = BTreeMap::new();
        let mut pending = vec![(build.top.clone(), 0)];
        while let Some((path, key)) = pending.pop() {
            let parent = &graph[key];
            let file = parent.file;
            let src = &index.files[file];
            if let std::collections::btree_map::Entry::Vacant(e) = modules.entry(file) {
                e.insert(syntax::parse(&src.text).map_err(diagnostic)?);
            }
            for call in &parent.instances {
                if callers.len() >= 20_000 {
                    return Err("E_LIMIT: more than 20000 instance paths in edit".into());
                }
                let child = format!("{path}.{}", call.name);
                let site = Site {
                    file,
                    token: call.token,
                };
                callers.insert(
                    child.clone(),
                    Caller {
                        target: graph[call.child].file,
                        site,
                    },
                );
                pending.push((child, call.child));
            }
        }
        Ok(Self {
            index,
            modules,
            callers,
        })
    }

    fn source(&self, id: usize) -> &File {
        &self.index.files[id]
    }

    fn module(&self, name: &str) -> Result<usize, String> {
        let mut matches = self
            .modules
            .iter()
            .filter(|(_, m)| m.name.text == name)
            .map(|(&id, _)| id);
        let file = matches
            .next()
            .ok_or_else(|| format!("no checked module {name}"))?;
        if matches.next().is_some() {
            return Err(format!("ambiguous module {name}"));
        }
        let token = self.source(file).token(&self.modules[&file].name)?;
        self.index.guard_unchecked(Site { file, token }, name)?;
        Ok(file)
    }

    fn single(&self, path: &str) -> Result<&Caller, String> {
        let owner = self
            .callers
            .get(path)
            .ok_or_else(|| format!("no checked instance {path}"))?;
        if let Some((other, _)) = self
            .callers
            .iter()
            .find(|(p, c)| *p != path && c.site == owner.site)
        {
            return Err(format!("{path} shares its source call with {other}"));
        }
        Ok(owner)
    }

    fn call(&self, site: Site) -> Result<&Instance, String> {
        let at = self.source(site.file).words[site.token].at;
        fn lookup(binding: &Binding, at: xumi::Span) -> Option<&Instance> {
            match binding {
                Binding::Instance(call) if call.name.at == at => Some(call),
                #[cfg(feature = "static-generate")]
                Binding::Generate(block) => match block.as_ref() {
                    syntax::Generate::Indexed(_, item) => lookup(item, at),
                    syntax::Generate::For(_, _, items) => items.iter().find_map(|b| lookup(b, at)),
                    syntax::Generate::If(_, yes, no) => {
                        yes.iter().chain(no).find_map(|b| lookup(b, at))
                    }
                },
                _ => None,
            }
        }
        self.modules[&site.file]
            .blocks
            .iter()
            .flat_map(|b| &b.bindings)
            .find_map(|b| lookup(b, at))
            .ok_or_else(|| "unresolved call declaration".into())
    }
}

impl File {
    fn token(&self, name: &Name) -> Result<usize, String> {
        self.index(name.at)
            .filter(|&i| self.word(i) == name.text)
            .ok_or_else(|| {
                format!(
                    "{}:{}:{}: unresolved declaration {}",
                    self.path, name.at.line, name.at.column, name.text
                )
            })
    }

    // The surrounding list is already parsed. Skip nested parameter lists,
    // calls and width expressions without treating their commas as bindings.
    fn close(&self, open: usize) -> Result<usize, String> {
        let mut depth = 0;
        for i in open..self.words.len() {
            match self.word(i) {
                "[" | "(" => depth += 1,
                "]" | ")" => depth -= 1,
                _ => (),
            }
            if depth == 0 {
                return Ok(i);
            }
        }
        Err("unclosed argument list".into())
    }

    fn port_list(&self, module: usize) -> Result<usize, String> {
        let mut open = module + 1;
        if self.word(open) == "[" {
            open = self.close(open)? + 1;
        }
        if self.word(open) != "(" {
            return Err(format!("{}: missing port list", self.path));
        }
        Ok(open)
    }
}

#[derive(Default)]
struct Patches {
    // Byte intervals in the unmodified files, applied from right to left.
    spans: BTreeMap<usize, BTreeMap<(usize, usize), String>>,
    parameters: BTreeMap<(usize, usize), Vec<String>>,
    required: BTreeSet<String>,
    names: BTreeSet<(usize, String)>,
    bytes: usize,
}

impl Patches {
    fn replace(
        &mut self,
        file: usize,
        start: usize,
        end: usize,
        value: &str,
    ) -> Result<(), String> {
        self.bytes = self.bytes.saturating_add(value.len());
        if self.bytes > LIMIT {
            return Err("E_LIMIT: edit text exceeds editor limit".into());
        }
        let dest = self
            .spans
            .entry(file)
            .or_default()
            .entry((start, end))
            .or_default();
        if start != end && !dest.is_empty() {
            return Err("E_DUP: duplicate edit of one assignment".into());
        }
        dest.push_str(value);
        Ok(())
    }

    fn append(&mut self, tree: &Tree, file: usize, open: usize, value: &str) -> Result<(), String> {
        let src = tree.source(file);
        let last = src.close(open)? - 1;
        let end = src.words[last].end;
        let sep = if last == open {
            ""
        } else if src.word(last) == "," {
            " "
        } else {
            ", "
        };
        let extra = self
            .spans
            .get(&file)
            .is_some_and(|p| p.contains_key(&(end, end)));
        let sep = if extra { ", " } else { sep };
        self.replace(file, end, end, &format!("{sep}{value}"))
    }

    fn fresh(&mut self, tree: &Tree, file: usize, name: &str) -> Result<(), String> {
        let tokens = syntax::lex(name).map_err(diagnostic)?;
        if tokens.len() != 2
            || tokens[0].text != name
            || !tokens[0].identifier()
            || tokens[0].reserved()
        {
            return Err(format!(
                "E_NAME: expected non-reserved identifier, got {name:?}"
            ));
        }
        let src = tree.source(file);
        // Include names in unselected branches: capturing an as-yet
        // unresolved reference would silently change another configuration.
        if (0..src.words.len()).any(|i| src.word(i) == name)
            || !self.names.insert((file, name.into()))
        {
            return Err(format!(
                "E_DUP: {name} would shadow an existing name in {}",
                src.path
            ));
        }
        Ok(())
    }

    fn rhs(&mut self, tree: &Tree, file: usize, label: usize, value: &str) -> Result<(), String> {
        let src = tree.source(file);
        let eq = if src.word(label + 1) == ":" {
            label + 3
        } else {
            label + 1
        };
        if src.word(eq) != "=" {
            return Err(format!("{}: expected simple named assignment", src.path));
        }
        self.rewrite(tree, file, eq + 1, value, Module::expression_len)
    }

    fn rewrite(
        &mut self,
        tree: &Tree,
        file: usize,
        first: usize,
        value: &str,
        length: fn(&Module, &str) -> xumi::Result<usize>,
    ) -> Result<(), String> {
        let src = tree.source(file);
        let start = src.words[first].start;
        let end = start + length(&tree.modules[&file], &src.text[start..]).map_err(diagnostic)?;
        // Keep comments and their original line terminators even for an
        // expression split over multiple lines.
        if src.text[start..end].contains('\n') {
            for (n, token) in src.words[first..]
                .iter()
                .take_while(|w| w.start < end)
                .enumerate()
            {
                self.replace(
                    file,
                    token.start,
                    token.end,
                    if n == 0 { value } else { "" },
                )?;
            }
            Ok(())
        } else {
            self.replace(file, start, end, value)
        }
    }

    fn action(&mut self, tree: &Tree, action: &Action) -> Result<(), String> {
        match action {
            Action::Parameter {
                instance,
                name,
                value,
            }
            | Action::Bind {
                instance,
                name,
                value,
            } => {
                let caller = tree.single(instance)?;
                let Site { file, token } = caller.site;
                let call = tree.call(caller.site)?;
                let src = tree.source(file);
                expression(&tree.modules[&file], value)?;
                let param = matches!(action, Action::Parameter { .. });
                let args = if param { &call.params } else { &call.inputs };
                if param {
                    parameter(&tree.modules[&caller.target], name)?;
                } else {
                    self.required.insert(format!("{instance}.{name}"));
                }
                if let Some((key, _)) = args.iter().find(|(key, _)| key.text == *name) {
                    return self.rhs(tree, file, src.token(key)?, value);
                }
                if !param {
                    return Err(format!("{instance}: no bound data port {name}"));
                }
                let (_, callee) = src.callee(token)?;
                let actual = format!("{name} = {value}");
                if src.word(callee + 1) == "[" {
                    self.append(tree, file, callee + 1, &actual)
                } else {
                    let offset = src.words[callee].end;
                    self.parameters
                        .entry((file, offset))
                        .or_default()
                        .push(actual);
                    Ok(())
                }
            }
            Action::Default {
                module,
                name,
                value,
            } => {
                let file = tree.module(module)?;
                let m = &tree.modules[&file];
                expression(m, value)?;
                let key = parameter(m, name)?;
                self.rhs(tree, file, tree.source(file).token(key)?, value)
            }
            Action::AddInput {
                module,
                name,
                ty,
                bindings,
            }
            | Action::ReplaceInput {
                module,
                name,
                ty,
                bindings,
            } => {
                let file = tree.module(module)?;
                let m = &tree.modules[&file];
                let src = tree.source(file);
                fragment(ty)?;
                if m.data_type_len(ty).map_err(diagnostic)? != ty.len() {
                    return Err("expected exactly one data type".into());
                }
                let add = matches!(action, Action::AddInput { .. });
                if add {
                    self.fresh(tree, file, name)?;
                    self.append(
                        tree,
                        file,
                        src.port_list(src.token(&m.name)?)?,
                        &format!("in {name}: {ty}"),
                    )?;
                } else {
                    let port = m
                        .ports
                        .iter()
                        .find(|p| p.name.text == *name && p.input)
                        .ok_or_else(|| format!("no input {module}.{name}"))?;
                    let token = src.token(&port.name)?;
                    if src.word(token - 1) != "in" || src.word(token + 1) != ":" {
                        return Err(format!("not a simple named input: {module}.{name}"));
                    }
                    self.rewrite(tree, file, token + 2, ty, Module::data_type_len)?;
                }
                let mut sites = BTreeMap::new();
                let mut count = 0;
                for (path, call) in tree.callers.iter().filter(|(_, c)| c.target == file) {
                    count += 1;
                    let value = bindings
                        .get(path)
                        .ok_or_else(|| format!("missing {path}.{name}"))?;
                    self.required.insert(format!("{path}.{name}"));
                    if let Some(previous) = sites.insert(call.site, value) {
                        if previous != value {
                            return Err(format!("{path}: shared call requires identical bindings"));
                        }
                        continue;
                    }
                    let Site { file, token } = call.site;
                    expression(&tree.modules[&file], value)?;
                    let parent = tree.source(file);
                    if add {
                        let (_, callee) = parent.callee(token)?;
                        self.append(
                            tree,
                            file,
                            parent.port_list(callee)?,
                            &format!("{name} = {value}"),
                        )?;
                    } else {
                        let (key, _) = tree
                            .call(call.site)?
                            .inputs
                            .iter()
                            .find(|(key, _)| key.text == *name)
                            .ok_or_else(|| format!("missing explicit binding for {path}.{name}"))?;
                        self.rhs(tree, file, parent.token(key)?, value)?;
                    }
                }
                if count != bindings.len() {
                    return Err(format!("unexpected caller of {module}"));
                }
                Ok(())
            }
            Action::Next {
                module,
                name,
                value,
                local,
            }
            | Action::Drive {
                module,
                name,
                value,
                local,
            } => {
                let file = tree.module(module)?;
                let m = &tree.modules[&file];
                expression(m, value)?;
                let next = matches!(action, Action::Next { .. });
                let mut eqs = m
                    .blocks
                    .iter()
                    .flat_map(|b| {
                        let assignments = if next { &b.next } else { &b.drives };
                        assignments.iter().map(move |(key, _)| (b, key))
                    })
                    .filter(|(_, key)| key.text == *name);
                let (block, key) = eqs
                    .next()
                    .ok_or_else(|| format!("no equation for {module}.{name}"))?;
                if eqs.next().is_some() {
                    return Err(format!("ambiguous equation for {module}.{name}"));
                }
                let src = tree.source(file);
                let label = src.token(key)?;
                if let Some(local) = local {
                    self.fresh(tree, file, local)?;
                    // Place a local before the contiguous run of equations,
                    // not before the declarations on which it depends.
                    let mut first = label - 1;
                    let mut previous = block
                        .next
                        .iter()
                        .chain(&block.drives)
                        .filter_map(|(key, _)| src.index(key.at))
                        .filter(|&i| i < label)
                        .collect::<Vec<_>>();
                    previous.sort_unstable();
                    for i in previous.into_iter().rev() {
                        if (i..first).any(|j| {
                            matches!(
                                src.word(j),
                                "let"
                                    | "inst"
                                    | "connect"
                                    | "if"
                                    | "for"
                                    | "port"
                                    | "send"
                                    | "accept"
                                    | "write"
                            )
                        }) {
                            break;
                        }
                        first = i - 1;
                    }
                    let at = src.words[first].start;
                    let prefix = &src.text[..at];
                    let indent = prefix.rsplit('\n').next().unwrap();
                    let separator = if indent.trim().is_empty() {
                        let newline = if prefix.ends_with(&format!("\r\n{indent}")) {
                            "\r\n"
                        } else {
                            "\n"
                        };
                        format!("{newline}{indent}")
                    } else {
                        " ".into()
                    };
                    self.replace(file, at, at, &format!("let {local} = {value}{separator}"))?;
                }
                self.rhs(tree, file, label, local.as_ref().unwrap_or(value))
            }
        }
    }
}

fn parameter<'a>(module: &'a Module, name: &str) -> Result<&'a Name, String> {
    module
        .params
        .iter()
        .map(|(k, _)| k)
        .find(|k| k.text == name)
        .ok_or_else(|| format!("{}: no public value parameter {name}", module.name.text))
}

fn fragment(value: &str) -> Result<(), String> {
    if value.is_empty()
        || value != value.trim()
        || value.contains(['\n', '\r'])
        || value.contains("//")
    {
        return Err("expected one unpadded fragment without comments or newlines".into());
    }
    Ok(())
}

fn expression(module: &Module, value: &str) -> Result<(), String> {
    fragment(value)?;
    if module.expression_len(value).map_err(diagnostic)? != value.len() {
        return Err("expected exactly one expression".into());
    }
    Ok(())
}

// Changing a parameter can switch a static branch. A path that still
// exists in the new graph may no longer denote the edited call. Added
// inputs and locals cannot change the ordinal of an instance declaration.
#[derive(Default, PartialEq)]
struct Targets {
    sites: BTreeMap<String, (String, usize)>,
    modules: BTreeMap<String, String>,
}

impl Targets {
    fn collect(tree: &Tree, ops: &[Action]) -> Result<Self, String> {
        let mut result = Self::default();
        if ops.len() > 1
            && ops
                .iter()
                .any(|op| matches!(op, Action::Parameter { .. } | Action::Default { .. }))
        {
            for op in ops {
                match op {
                    Action::Parameter { instance, .. } | Action::Bind { instance, .. } => {
                        let caller = tree.single(instance)?;
                        let file = tree.source(caller.site.file);
                        let ordinal = file
                            .decls
                            .range(..caller.site.token)
                            .filter(|(_, d)| d.role == Role::Instance)
                            .count();
                        result
                            .sites
                            .insert(instance.clone(), (file.path.clone(), ordinal));
                    }
                    Action::Default { module, .. }
                    | Action::Drive { module, .. }
                    | Action::Next { module, .. }
                    | Action::AddInput { module, .. }
                    | Action::ReplaceInput { module, .. } => {
                        let file = tree.source(tree.module(module)?);
                        result.modules.insert(module.clone(), file.path.clone());
                    }
                }
            }
        }
        Ok(result)
    }
}

#[derive(Default)]
pub(crate) struct Draft {
    pub overlays: Texts,
    pub required: BTreeSet<String>,
    targets: Targets,
}

impl Draft {
    pub fn verify(&self, sources: &Texts, build: &Build, ops: &[Action]) -> Result<(), String> {
        if self.targets != Targets::default() {
            let tree = Tree::new(sources, build)?;
            if self.targets != Targets::collect(&tree, ops)? {
                return Err("E_EDIT: parameter change redirected a selected declaration".into());
            }
            for op in ops {
                if let Action::AddInput {
                    module, bindings, ..
                }
                | Action::ReplaceInput {
                    module, bindings, ..
                } = op
                {
                    let target = tree.module(module)?;
                    if !bindings.keys().eq(tree
                        .callers
                        .iter()
                        .filter(|(_, c)| c.target == target)
                        .map(|(p, _)| p))
                    {
                        return Err(format!("E_EDIT: callers of {module} changed during edit"));
                    }
                }
            }
        }
        Ok(())
    }
}

pub(crate) fn plan(sources: &Texts, build: &Build, ops: &[Action]) -> Result<Draft, String> {
    let tree = Tree::new(sources, build)?;
    let mut patches = Patches::default();
    for (i, action) in ops.iter().enumerate() {
        patches
            .action(&tree, action)
            .map_err(|e| format!("edits[{i}]: {e}"))?;
    }
    for ((file, at), params) in std::mem::take(&mut patches.parameters) {
        patches.replace(file, at, at, &format!("[{}]", params.join(", ")))?;
    }
    let mut edits = Texts::new();
    for (id, changes) in patches.spans {
        let src = tree.source(id);
        let mut text = src.text.clone();
        let mut boundary = text.len();
        for ((start, end), new) in changes.into_iter().rev() {
            if end > boundary {
                return Err(format!("{}: overlapping edits", src.path));
            }
            text.replace_range(start..end, &new);
            boundary = start;
        }
        if text.len() > LIMIT {
            return Err(format!("E_LIMIT: {} exceeds editor limit", src.path));
        }
        if text != src.text {
            edits.insert(src.path.clone(), text);
        }
    }
    Ok(Draft {
        overlays: edits,
        required: patches.required,
        targets: Targets::collect(&tree, ops)?,
    })
}
