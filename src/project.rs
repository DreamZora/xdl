//! Checked, in-memory source snapshots. Only the last successful build is a
//! candidate for reuse. A Build can outlive its Project and owns no live state.
use crate::elab::Builder;
use crate::syntax::{self, Binding, Module, Name};
use crate::{rtl, timing, Compilation, Error, Result, Span};
use num_bigint::BigUint;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::sync::{Arc, Mutex, OnceLock};

type Params = BTreeMap<String, BigUint>;
type Renders = Arc<Mutex<BTreeMap<(String, bool, bool), String>>>;

#[derive(Debug)]
struct Source {
    path: String,
    text: String,
    module: OnceLock<Result<Module>>,
}

impl Source {
    fn parse(&self) -> Result<&Module> {
        self.module
            .get_or_init(|| syntax::parse(&self.text))
            .as_ref()
            .map_err(Clone::clone)
    }
}

fn locate(mut e: Error, file: &str) -> Error {
    e.source.get_or_insert_with(|| file.to_owned());
    e
}

#[derive(Debug, Default)]
pub struct Project {
    previous: Option<Build>,
    external: Vec<(String, String)>,
}

#[derive(Debug, Default, Clone)]
pub struct Build {
    /// Top retains its XDL name. Child symbols encode the effective parameters.
    pub top: String,
    pub definitions: BTreeMap<String, Arc<Compilation>>,
    /// Each symbol occurs once, after all of its dependencies.
    pub order: Vec<String>,
    pub rebuilt: Vec<String>,
    pub reused: Vec<String>,
    sources: BTreeMap<String, Arc<Source>>,
    rendered: BTreeMap<String, Renders>,
}

impl Build {
    pub fn root(&self) -> &Compilation {
        &self.definitions[&self.top]
    }

    pub(crate) fn module(&self, symbol: &str) -> &Module {
        self.sources[&self.definitions[symbol].design.module]
            .parse()
            .expect("checked source")
    }

    /// Cache each definition independently of the others. The symbol is part
    /// of the owning entry and the key includes all code generation options.
    pub fn rtl(&self, target: &str, comments: bool, simulation: bool) -> Result<String> {
        let mut result = String::new();
        let target = if target == "rtl" { "sv" } else { target };
        let key = (target.to_owned(), comments, simulation);
        for symbol in &self.order {
            let mut cache = self.rendered[symbol].lock().expect("render cache");
            let text = match cache.entry(key.clone()) {
                std::collections::btree_map::Entry::Occupied(old) => old.into_mut(),
                std::collections::btree_map::Entry::Vacant(new) => {
                    let d = &self.definitions[symbol].design;
                    new.insert(
                        rtl::emit_definition(d, symbol, target, comments, simulation)
                            .map_err(|e| locate(e, &d.source))?,
                    )
                }
            };
            result.push_str(text);
        }
        Ok(result)
    }

    fn index(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        old: Option<&Build>,
    ) -> Result<()> {
        let by_path: BTreeMap<_, _> = old
            .into_iter()
            .flat_map(|b| b.sources.iter())
            .map(|(name, src)| (src.path.as_str(), (name, src)))
            .collect();
        for (path, text) in sources {
            let (name, source) = if let Some((name, src)) =
                by_path.get(path.as_str()).filter(|(_, s)| s.text == *text)
            {
                ((*name).clone(), Arc::clone(src))
            } else {
                let name = syntax::module_name(text).map_err(|e| locate(e, path))?;
                (
                    name.text,
                    Arc::new(Source {
                        path: path.clone(),
                        text: text.clone(),
                        module: OnceLock::new(),
                    }),
                )
            };
            if path == top_path {
                self.top = name.clone();
            }
            if let Some(first) = self.sources.insert(name.clone(), source) {
                let at = syntax::module_name(text)?.at;
                return Err(locate(
                    Error::new(
                        at,
                        "E_MODULE",
                        format!("duplicate module {name}, also in {}", first.path),
                    ),
                    path,
                ));
            }
        }
        if self.top.is_empty() {
            return Err(locate(
                Error::new(
                    Span {
                        line: 1,
                        column: 1,
                        end_column: 1,
                    },
                    "E_MODULE",
                    "missing top source",
                ),
                top_path,
            ));
        }
        Ok(())
    }

    // Propagate source changes towards callers even if the port list stayed the same.
    fn unchanged(&self, old: &Build, reuse_top_timing: bool) -> BTreeSet<String> {
        let mut clean = BTreeSet::new();
        for key in &old.order {
            let d = &old.definitions[key].design;
            if (reuse_top_timing || key != &old.top)
                && self
                    .sources
                    .get(&d.module)
                    .is_some_and(|s| Arc::ptr_eq(s, &old.sources[&d.module]))
                && d.instances.iter().all(|i| clean.contains(&i.definition))
            {
                clean.insert(key.clone());
            }
        }
        clean
    }

    fn import(&mut self, old: &Build, key: &str, exported: &str) {
        let mut stack = vec![(key, false)];
        while let Some((symbol, done)) = stack.pop() {
            if self.definitions.contains_key(symbol) {
                continue;
            }
            let unit = &old.definitions[symbol];
            if !done {
                stack.push((symbol, true));
                stack.extend(
                    unit.design
                        .instances
                        .iter()
                        .rev()
                        .map(|i| (i.definition.as_str(), false)),
                );
                continue;
            }
            // Moving between a top and an instance changes only the module
            // header, not the checked graph or the symbols of its children.
            let name = if symbol == key { exported } else { symbol };
            let rtl = if name == symbol {
                old.rendered[symbol].clone()
            } else {
                Renders::default()
            };
            self.order.push(name.into());
            self.reused.push(name.into());
            self.definitions.insert(name.into(), unit.clone());
            self.rendered.insert(name.into(), rtl);
        }
    }
}

impl Project {
    /// Each call provides a complete set of files, indexed by source path.
    pub fn build(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Params,
    ) -> Result<Build> {
        self.build_with_timing(sources, top_path, params, &[])
    }

    pub fn build_with_timing(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Params,
        files: &[(&str, &str)],
    ) -> Result<Build> {
        let mut next = Build::default();
        let old = self.previous.as_ref();
        next.index(sources, top_path, old)?;
        let external: Vec<_> = files
            .iter()
            .map(|&(p, t)| (p.to_owned(), t.to_owned()))
            .collect();
        let clean = old
            .map(|b| {
                let same_top = b.top == next.top;
                // Outside constraints belong exclusively to the selected root.
                let same_timing = if same_top {
                    self.external == external
                } else {
                    self.external.is_empty()
                };
                next.unchanged(b, same_timing)
            })
            .unwrap_or_default();
        let mut walk = Walk {
            next,
            old,
            clean,
            stack: Vec::new(),
            active: BTreeSet::new(),
        };
        walk.run(params, files)?;
        let result = walk.next;
        self.previous = Some(result.clone());
        self.external = external;
        Ok(result)
    }
}

struct Request {
    site: Name,
    module: Name,
    params: Params,
}

struct Frame {
    builder: Builder,
    symbol: String,
    path: String,
    call_at: Option<Span>,
    source: Arc<Source>,
    requests: std::vec::IntoIter<Request>,
    children: BTreeMap<String, String>,
}

struct Walk<'a> {
    next: Build,
    old: Option<&'a Build>,
    clean: BTreeSet<String>,
    stack: Vec<Frame>,
    active: BTreeSet<String>,
}

impl Walk<'_> {
    /// Explicit postorder traversal also covers long chains and diamonds.
    fn run(&mut self, params: &Params, files: &[(&str, &str)]) -> Result<()> {
        let top = self.next.top.clone();
        let source = self.next.sources[&top].clone();
        self.enter(source.clone(), top, params, None, !files.is_empty())
            .map_err(|e| locate(e, &source.path))?;
        while let Some(parent) = self.stack.last_mut() {
            if let Some(call) = parent.requests.next() {
                let path = format!("{}.{}", parent.path, call.site.text);
                let from = parent.source.path.clone();
                let at = call.site.at;
                let name = &call.module.text;
                let child = self.next.sources.get(name).cloned().ok_or_else(|| {
                    locate(
                        Error::new(
                            call.module.at,
                            "E_MODULE",
                            format!("unknown module {name} at {path}, supply it with --lib"),
                        ),
                        &from,
                    )
                })?;
                if self.active.contains(name) {
                    return Err(locate(
                        Error::new(
                            at,
                            "E_CYCLE",
                            format!("recursive instance {path} -> {name}"),
                        ),
                        &from,
                    ));
                }
                let parent_index = self.stack.len() - 1;
                let symbol = self
                    .enter(child.clone(), path.clone(), &call.params, Some(at), false)
                    .map_err(|e| {
                        let mut e = locate(e, &child.path);
                        e.message
                            .push_str(&format!(" at {path} ({from}:{}:{})", at.line, at.column));
                        e
                    })?;
                self.stack[parent_index]
                    .children
                    .insert(call.site.text, symbol);
            } else {
                let frame = self.stack.pop().expect("unfinished definition");
                let source = frame.source.clone();
                let path = frame.path.clone();
                let call_at = frame.call_at;
                self.finish(frame, files).map_err(|mut e| {
                    if let Some((parent, at)) = self.stack.last().zip(call_at) {
                        e.message.push_str(&format!(
                            " in instance {path} called from {}:{}:{}",
                            parent.source.path, at.line, at.column
                        ));
                    }
                    locate(e, &source.path)
                })?;
            }
        }
        Ok(())
    }

    fn enter(
        &mut self,
        source: Arc<Source>,
        path: String,
        params: &Params,
        call_at: Option<Span>,
        external: bool,
    ) -> Result<String> {
        let m = source.parse()?;
        let mut builder = Builder::start(&source.path, m, params)?;
        let top = self.stack.is_empty();
        if !top && !m.timing.is_empty() {
            return Err(Error::new(
                m.name.at,
                "E_TIMING_UNSUPPORTED",
                "timing in a child requires hierarchical clock binding",
            ));
        }
        let specialized = || {
            let mut key = m.name.text.clone();
            for (name, _) in &m.params {
                write!(
                    key,
                    "${}${}",
                    name.text, builder.design.parameters[&name.text]
                )
                .unwrap();
            }
            key
        };
        let symbol = if top {
            m.name.text.clone()
        } else {
            specialized()
        };
        if self.next.definitions.contains_key(&symbol) {
            return Ok(symbol);
        }
        if let Some(old) = self.old {
            let was_top = old.top == m.name.text;
            let previous = if was_top {
                &old.top
            } else if top {
                &specialized()
            } else {
                &symbol
            };
            if (was_top || !external)
                && self.clean.contains(previous)
                && old.definitions[previous].design.parameters == builder.design.parameters
            {
                self.next.import(old, previous, &symbol);
                return Ok(symbol);
            }
        }
        builder.prepare(m)?;
        let mut requests = Vec::new();
        let mut names = BTreeSet::new();
        for binding in m.blocks.iter().flat_map(|b| &b.bindings) {
            if let Binding::Instance(call) = binding {
                if !names.insert(&call.name.text) {
                    return Err(Error::new(
                        call.name.at,
                        "E_DUP",
                        format!("duplicate instance {}", call.name.text),
                    ));
                }
                requests.push(Request {
                    site: call.name.clone(),
                    module: call.module.clone(),
                    params: builder.arguments(call).map_err(|mut e| {
                        e.message
                            .push_str(&format!(" at {path}.{}", call.name.text));
                        e
                    })?,
                });
            }
        }
        self.active.insert(m.name.text.clone());
        self.stack.push(Frame {
            builder,
            symbol: symbol.clone(),
            path,
            call_at,
            source,
            requests: requests.into_iter(),
            children: BTreeMap::new(),
        });
        Ok(symbol)
    }

    fn finish(&mut self, frame: Frame, files: &[(&str, &str)]) -> Result<()> {
        let m = frame.source.parse()?;
        let children = frame
            .children
            .iter()
            .map(|(name, symbol)| {
                (
                    name.clone(),
                    (symbol.as_str(), &self.next.definitions[symbol].design),
                )
            })
            .collect();
        let (design, constants) = frame.builder.finish(m, &frame.path, &children)?;
        let timing = timing::check(
            &design,
            m,
            &constants,
            if self.stack.is_empty() { files } else { &[] },
        )?;
        self.active.remove(&design.module);
        self.next.definitions.insert(
            frame.symbol.clone(),
            Arc::new(Compilation { design, timing }),
        );
        self.next
            .rendered
            .insert(frame.symbol.clone(), Renders::default());
        self.next.rebuilt.push(frame.symbol.clone());
        self.next.order.push(frame.symbol);
        Ok(())
    }
}
