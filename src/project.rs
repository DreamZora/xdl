//! Checked, in-memory source snapshots. Only the last successful build is a
//! candidate for reuse. A Build can outlive its Project and owns no live state.
mod connections;
mod imports;
mod observations;
#[cfg(feature = "static-generate")]
use crate::elab::generate::{Budget, Expanded};
use crate::elab::{constant, Builder};
use crate::syntax::{self, Binding, Module, Name};
use crate::{rtl, timing, Error, Parameters, Result, Span};
pub use imports::{
    has_imports, load_imports, load_imports_at, load_imports_with_resolver, load_mapped_imports_at,
    source_graph_with_libraries, source_manifest, source_manifest_with_libraries, source_path,
    valid_library_key,
};
use num_bigint::BigUint;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

type Params = BTreeMap<String, BigUint>;
type Renders = Arc<Mutex<BTreeMap<(String, bool, bool), rtl::Chunk>>>;

#[derive(Debug)]
struct Source {
    path: String,
    text: String,
    scope: imports::Scope,
    module: OnceLock<Result<Module>>,
    checked: constant::Checked,
    rtl_path: OnceLock<String>,
}

impl Source {
    fn parse(&self) -> Result<&Module> {
        self.module
            .get_or_init(|| {
                let mut module = syntax::parse(&self.text)?;
                self.scope.qualify(&mut module.name.text);
                Ok(module)
            })
            .as_ref()
            .map_err(Clone::clone)
    }
}

fn locate(mut e: Error, file: &str) -> Error {
    e.source.get_or_insert_with(|| file.to_owned());
    e
}

// Drafts may fork the last good build. Cloning shares checked definitions
// and bounded cone summaries, not live simulation or user input buffers.
#[derive(Clone, Debug, Default)]
pub struct Project {
    // Fixed for the lifetime of a project: optimized and source wiring
    // snapshots must never share the incremental cache.
    source_bindings: bool,
    previous: Option<Build>,
    // Only the project owns the bounded cross-edit cache. No old Build
    // snapshot can keep it alive after a successful replacement.
    cones: connections::Summaries,
    replay: ReplayArgs,
}

// Repeated requests must never retain an extra copy of an unbounded key map.
// The root design already has the full effective parameter list.
#[derive(Clone, Debug, Default)]
enum ReplayArgs {
    #[default]
    Ineligible,
    Defaults,
    AllExplicit,
}

/// The immutable graph shared between an elaborated definition and its
/// single-module simulation plan. It does not hold the plan cache itself.
#[derive(Debug)]
pub struct DefinitionIr {
    pub design: crate::ir::Design,
}

impl std::ops::Deref for Definition {
    type Target = DefinitionIr;

    fn deref(&self) -> &Self::Target {
        &self.graph
    }
}

// Expansion changes binding bodies only. The checked IR already holds all
// drivers; mapping additionally needs the original formal and actual sites.
// Consume the temporary syntax tree, retaining neither argument subtrees
// nor generated lets once their checked drivers exist.
pub(crate) type PinOrigins = BTreeMap<String, Box<[(Name, Span)]>>;

fn expanded_pins(module: Module) -> PinOrigins {
    module
        .blocks
        .into_iter()
        .flat_map(|block| block.bindings)
        .filter_map(|binding| {
            let Binding::Instance(call) = binding else {
                return None;
            };
            let pins = call
                .inputs
                .into_iter()
                .map(|(port, expr)| (port, expr.at))
                .collect();
            Some((call.name.text, pins))
        })
        .collect()
}

/// Checked hardware is shared regardless of board and instance constraints.
#[derive(Debug)]
pub struct Definition {
    #[cfg(all(feature = "named-data", feature = "static-generate"))]
    pub(crate) views: Option<Box<crate::elab::Views>>,
    #[cfg(feature = "named-data")]
    pub(crate) type_arguments: Option<Box<crate::elab::Payloads>>,
    #[cfg(feature = "named-data")]
    port_templates: crate::elab::Payloads,
    eval_cost: constant::Cost,
    #[cfg(feature = "static-generate")]
    expansion_cost: Option<Budget>,
    pub(crate) expanded_pins: Option<Arc<PinOrigins>>,
    pub(crate) graph: Arc<DefinitionIr>,
    pub(crate) constants: Params,
    pub(crate) verification: Vec<crate::verification::Block>,
    pub(crate) unverified: bool,
    pub(crate) forward: bool,
    /// Local and transitive users of a shared synchronous-release chain.
    pub(crate) release_domains: BTreeSet<String>,
    // Each new specialization starts empty. Only a reused definition with
    // unchanged transitive children carries a simulation plan across builds.
    pub(crate) simulation: OnceLock<Box<crate::sim::SimulationPlan>>,
    // A relocatable program belongs to the checked definition, never to a
    // filename or a particular instance of the current root.
    pub(crate) fragment: OnceLock<Box<crate::sim::Fragment>>,
}

#[derive(Debug, Default)]
pub struct BuildTimes {
    pub hardware: Duration,
    pub timing: Duration,
}

#[derive(Debug, Default, Clone)]
pub struct Build {
    /// Only the project has a physical top and complete clock connections.
    pub timing: Arc<timing::TimingIr>,
    pub timing_rebound: bool,
    /// Top retains its Xumi name. Child symbols encode the effective parameters.
    pub top: String,
    pub definitions: BTreeMap<String, Arc<Definition>>,
    /// Each symbol occurs once, after all of its dependencies.
    pub order: Vec<String>,
    pub rebuilt: Vec<String>,
    pub reused: Vec<String>,
    notices: Vec<crate::ParameterNotice>,
    plain: bool,
    sources: BTreeMap<String, Arc<Source>>,
    library_files: Arc<BTreeMap<String, String>>,
    /// Explicit logical names and exact contents. No filesystem lookup in elaboration.
    images: Arc<BTreeMap<String, String>>,
    // Keep exact constraint inputs with the immutable snapshot, even if a
    // later build only changed comments and produced the same Timing IR.
    pub(crate) external: Arc<Vec<(String, String)>>,
    rendered: BTreeMap<String, Renders>,
}

// Same module headers and paths let a normal edit reuse the index comparison.
// Anything that might change lookup or diagnostic order uses the full index.
enum Revision {
    Identical,
    Edited(BTreeMap<String, Arc<Source>>),
    Reindex,
}

impl Build {
    // The public, owned result may outlive the project. Move its observations
    // instead of cloning them into both the cache and the caller.
    fn owned_snapshot(&mut self) -> Self {
        Self {
            rebuilt: std::mem::take(&mut self.rebuilt),
            reused: std::mem::take(&mut self.reused),
            ..self.clone()
        }
    }

    fn compare_sources(&self, files: &BTreeMap<String, String>) -> Revision {
        if self.sources.len() + self.library_files.len() != files.len() {
            return Revision::Reindex;
        }
        let mut edits = Vec::new();
        for (name, source) in &self.sources {
            let Some(text) = files.get(&source.path) else {
                return Revision::Reindex;
            };
            if *text == source.text {
                continue;
            }
            if !self.plain
                || !imports::ordinary(text)
                || !syntax::module_name(text).is_ok_and(|header| header.text == *name)
            {
                return Revision::Reindex;
            }
            edits.push((name, source, text));
        }
        if self
            .library_files
            .iter()
            .any(|(p, t)| files.get(p) != Some(t))
        {
            return Revision::Reindex;
        }
        if edits.is_empty() {
            return Revision::Identical;
        }
        // Check every header before copying the index. A later rename or
        // duplicate must report the ordinary full-index diagnostic first.
        let mut current = self.sources.clone();
        for (name, source, text) in edits {
            *current.get_mut(name).expect("key from this same index") = Arc::new(Source {
                path: source.path.clone(),
                text: text.clone(),
                scope: imports::Scope::default(),
                module: OnceLock::new(),
                checked: constant::Checked::new(),
                rtl_path: OnceLock::new(),
            });
        }
        Revision::Edited(current)
    }

    /// Exact input text for this snapshot. Use Project::build_with_images
    /// to replace an image and invalidate its consumers.
    pub fn images(&self) -> &BTreeMap<String, String> {
        &self.images
    }

    /// Stable across cold, hot and replay builds for the same snapshot.
    pub fn notices(&self) -> &[crate::ParameterNotice] {
        &self.notices
    }

    pub fn root(&self) -> &Definition {
        &self.definitions[&self.top]
    }

    /// Exact external constraint paths and text in build order, including comments.
    pub fn timing_files(&self) -> &[(String, String)] {
        &self.external
    }

    pub fn source_files(&self) -> impl Iterator<Item = (&str, &str)> {
        self.sources
            .values()
            .map(|s| (s.path.as_str(), s.text.as_str()))
            .chain(
                self.library_files
                    .iter()
                    .map(|(p, t)| (p.as_str(), t.as_str())),
            )
    }

    // source_path may relativize an absolute path against the current
    // directory. Freeze its first spelling for both cached RTL and maps.
    pub(crate) fn comment_path(&self, d: &crate::ir::Design, comments: bool) -> Option<&str> {
        comments.then(|| {
            self.sources[&d.module]
                .rtl_path
                .get_or_init(|| rtl::source_path(&d.source))
                .as_str()
        })
    }

    // Timing, declarations and verification coverage use the original
    // checked template. Concrete instance inputs use the saved pin sites.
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
        for symbol in &self.order {
            self.with_rendered(symbol, target, comments, simulation, false, |chunk| {
                result.push_str(&chunk.text);
            })?;
        }
        Ok(result)
    }

    // A text-only hit cannot supply locations. Upgrade that one entry on
    // demand, never invalidating a successful render if the upgrade fails.
    pub(crate) fn with_rendered<T>(
        &self,
        symbol: &str,
        target: &str,
        comments: bool,
        simulation: bool,
        trace: bool,
        consume: impl FnOnce(&rtl::Chunk) -> T,
    ) -> Result<T> {
        let mut cache = self.rendered[symbol].lock().expect("render cache");
        let key = (target.to_owned(), comments, simulation);
        if let Some(hit) = cache.get(&key).filter(|c| !trace || c.traced()) {
            return Ok(consume(hit));
        }
        let d = &*self.output_design(symbol);
        let mut chunk = rtl::render(
            d,
            symbol,
            target,
            self.comment_path(d, comments),
            simulation,
            trace,
        )
        .map_err(|e| locate(e, &d.source))?;
        let result = consume(&chunk);
        chunk.trim_sites();
        cache.insert(key, chunk);
        Ok(result)
    }

    fn index(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        old: Option<&Build>,
        libraries: &BTreeMap<String, String>,
    ) -> Result<()> {
        let by_path: BTreeMap<_, _> = old
            .into_iter()
            .flat_map(|b| b.sources.iter())
            .map(|(name, src)| (src.path.as_str(), (name, src)))
            .collect();
        self.plain = !has_imports(sources);
        let mut index = if !self.plain {
            let catalog = imports::Catalog::index(sources, libraries, None)?;
            catalog.check_top(top_path)?;
            catalog
        } else {
            imports::Catalog::default()
        };
        self.library_files = Arc::new(std::mem::take(&mut index.libraries));
        for (path, text) in sources {
            if self.library_files.contains_key(path) {
                if path == top_path {
                    let syntax::Header::Library { name, .. } = syntax::header(text)? else {
                        unreachable!()
                    };
                    return Err(locate(
                        Error::new(
                            name.at,
                            "E_LIBRARY",
                            "expected a top module, use --emit sources to inspect a library",
                        ),
                        path,
                    ));
                }
                continue;
            }
            let (header, scope) = index.modules.remove(path).unzip();
            let scope = scope.unwrap_or_default();
            let (name, source) = if let Some((name, src)) = by_path
                .get(path.as_str())
                .filter(|(_, s)| s.text == *text && s.scope == scope)
            {
                ((*name).clone(), Arc::clone(src))
            } else {
                let mut name = match header {
                    Some(item) => item,
                    None => syntax::module_name(text).map_err(|e| locate(e, path))?,
                };
                scope.qualify(&mut name.text);
                (
                    name.text,
                    Arc::new(Source {
                        path: path.clone(),
                        text: text.clone(),
                        scope,
                        module: OnceLock::new(),
                        checked: constant::Checked::new(),
                        rtl_path: OnceLock::new(),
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
                    )
                    .related(&first.path, syntax::module_name(&first.text)?.at),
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
    fn unchanged(&self, old: &Build) -> BTreeSet<String> {
        let mut clean = BTreeSet::new();
        for key in &old.order {
            let d = &old.definitions[key].design;
            if self
                .sources
                .get(&d.module)
                .is_some_and(|s| Arc::ptr_eq(s, &old.sources[&d.module]))
                && d.memories
                    .iter()
                    .filter_map(|m| m.image.as_ref())
                    .all(|name| self.images.get(name) == old.images.get(name))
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
            // A non-root definition may take synchronized reset from its
            // parent. The checked graph can be reused across this boundary,
            // but its generated interface and release logic must be rendered again.
            let name = if symbol == key { exported } else { symbol };
            let rtl = if name == symbol && (symbol == old.top) == (name == self.top) {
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

struct SourceSnapshot<'a> {
    #[cfg(feature = "named-data")]
    words: Option<&'a BTreeMap<String, crate::ir::Type>>,
    files: &'a BTreeMap<String, String>,
    libraries: &'a BTreeMap<String, String>,
}

impl Project {
    /// Inspect exact, typed source driver expressions before coalescing
    /// independent updates. Wiring contracts may name any hop in the chain.
    pub fn for_wiring() -> Self {
        Self {
            source_bindings: true,
            ..Self::default()
        }
    }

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
        self.build_with_images(sources, top_path, params, files, &BTreeMap::new())
    }

    /// Provide one complete source, constraint and memory snapshot. Image keys
    /// are logical identifiers from `init`, not paths resolved by the library.
    pub fn build_with_images(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Params,
        files: &[(&str, &str)],
        images: &BTreeMap<String, String>,
    ) -> Result<Build> {
        self.build_with_libraries(sources, top_path, params, files, images, &BTreeMap::new())
    }

    /// Build an immutable snapshot using explicit logical library roots.
    /// Each value is a key in the source snapshot, independent of its importer.
    pub fn build_with_libraries(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Params,
        files: &[(&str, &str)],
        images: &BTreeMap<String, String>,
        libraries: &BTreeMap<String, String>,
    ) -> Result<Build> {
        self.build_configured(
            sources,
            top_path,
            &crate::parameters::numeric(params),
            files,
            images,
            libraries,
        )
    }

    /// Typed value parameter variant of [Self::build_with_libraries].
    pub fn build_configured(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Parameters,
        files: &[(&str, &str)],
        images: &BTreeMap<String, String>,
        libraries: &BTreeMap<String, String>,
    ) -> Result<Build> {
        self.build_inner(
            SourceSnapshot {
                #[cfg(feature = "named-data")]
                words: None,
                files: sources,
                libraries,
            },
            top_path,
            params,
            files,
            images,
            None,
        )
        .map(Build::owned_snapshot)
    }

    /// Same checks as [Self::build_with_libraries], borrowing the successful
    /// snapshot until the next mutable access. This avoids copying definition,
    /// source and render indices for clients that consume one build at a time.
    pub fn build_with_libraries_ref(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Params,
        files: &[(&str, &str)],
        images: &BTreeMap<String, String>,
        libraries: &BTreeMap<String, String>,
    ) -> Result<&Build> {
        self.build_configured_ref(
            sources,
            top_path,
            &crate::parameters::numeric(params),
            files,
            images,
            libraries,
        )
    }

    /// Typed value parameter variant of [Self::build_with_libraries_ref].
    pub fn build_configured_ref(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Parameters,
        files: &[(&str, &str)],
        images: &BTreeMap<String, String>,
        libraries: &BTreeMap<String, String>,
    ) -> Result<&Build> {
        self.build_inner(
            SourceSnapshot {
                #[cfg(feature = "named-data")]
                words: None,
                files: sources,
                libraries,
            },
            top_path,
            params,
            files,
            images,
            None,
        )
        .map(|build| &*build)
    }

    /// Check an exported module for a concrete word specialization. A probe
    /// never participates in an ordinary project's default or replay cache.
    #[cfg(feature = "named-data")]
    pub fn probe_words(
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Params,
        images: &BTreeMap<String, String>,
        libraries: &BTreeMap<String, String>,
        words: &BTreeMap<String, crate::ir::Type>,
    ) -> Result<Build> {
        Self::probe_configured_words(
            sources,
            top_path,
            &crate::parameters::numeric(params),
            images,
            libraries,
            words,
        )
    }

    /// Probe a payload specialization with typed value arguments.
    #[cfg(feature = "named-data")]
    pub fn probe_configured_words(
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Parameters,
        images: &BTreeMap<String, String>,
        libraries: &BTreeMap<String, String>,
        words: &BTreeMap<String, crate::ir::Type>,
    ) -> Result<Build> {
        let mut probe = Project::default();
        probe.build_inner(
            SourceSnapshot {
                files: sources,
                libraries,
                words: Some(words),
            },
            top_path,
            params,
            &[],
            images,
            None,
        )?;
        Ok(probe.previous.unwrap())
    }

    /// As build_with_timing, with separate clocks for hardware versus
    /// constraint resolution. No timer reads on the normal compiler path.
    pub fn build_profiled(
        &mut self,
        sources: &BTreeMap<String, String>,
        top_path: &str,
        params: &Params,
        files: &[(&str, &str)],
    ) -> Result<(Build, BuildTimes)> {
        let mut times = BuildTimes::default();
        let build = self.build_inner(
            SourceSnapshot {
                #[cfg(feature = "named-data")]
                words: None,
                files: sources,
                libraries: &BTreeMap::new(),
            },
            top_path,
            &crate::parameters::numeric(params),
            files,
            &BTreeMap::new(),
            Some(&mut times),
        )?;
        Ok((build.owned_snapshot(), times))
    }

    fn build_inner(
        &mut self,
        sources: SourceSnapshot<'_>,
        top_path: &str,
        params: &Parameters,
        files: &[(&str, &str)],
        images: &BTreeMap<String, String>,
        profile: Option<&mut BuildTimes>,
    ) -> Result<&mut Build> {
        let start = profile.as_ref().map(|_| Instant::now());
        let old = self.previous.as_ref();
        let eligible = old.filter(|b| {
            !matches!(self.replay, ReplayArgs::Ineligible)
                && sources.libraries.is_empty()
                && b.sources[&b.top].path == top_path
        });
        let revision = eligible.map_or(Revision::Reindex, |b| b.compare_sources(sources.files));
        let same_images = old.filter(|b| b.images.as_ref() == images);
        if eligible.is_some_and(|b| {
            matches!(revision, Revision::Identical)
                && same_images.is_some()
                && match self.replay {
                    ReplayArgs::Ineligible => false,
                    ReplayArgs::Defaults => params.is_empty(),
                    ReplayArgs::AllExplicit => b.root().design.matches_parameters(params),
                }
                && b.external
                    .iter()
                    .map(|(p, t)| (p.as_str(), t.as_str()))
                    .eq(files.iter().copied())
        }) {
            let result = self.previous.as_mut().expect("eligible snapshot");
            result.timing_rebound = false;
            // While visiting definitions we append each symbol to exactly one
            // of rebuilt and reused, in postorder. An all-reused borrowed
            // snapshot already has the full list, including its allocations.
            if result.reused.len() != result.order.len() {
                result.rebuilt.clear();
                result.reused.clone_from(&result.order);
            }
            if let (Some(times), Some(start)) = (profile, start) {
                times.hardware = start.elapsed();
                times.timing = Duration::ZERO;
            }
            return Ok(result);
        }
        let mut next = Build {
            images: same_images.map_or_else(|| Arc::new(images.clone()), |b| b.images.clone()),
            ..Build::default()
        };
        match (eligible, revision) {
            (Some(b), Revision::Edited(sources)) => {
                next.sources = sources;
                next.plain = true;
                next.top.clone_from(&b.top);
            }
            (Some(b), Revision::Identical) => {
                next.sources.clone_from(&b.sources);
                next.library_files = Arc::clone(&b.library_files);
                next.plain = b.plain;
                next.top.clone_from(&b.top);
            }
            _ => next.index(sources.files, top_path, old, sources.libraries)?,
        }
        let clean = old.map(|b| next.unchanged(b)).unwrap_or_default();
        let mut walk = Walk {
            source_bindings: self.source_bindings,
            #[cfg(feature = "named-data")]
            words: sources.words,
            programs: Default::default(),
            eval_cost: Default::default(),
            #[cfg(feature = "static-generate")]
            budget: Budget::default(),
            next,
            old,
            prior: &self.cones,
            transferred: 0,
            clean,
            stack: Vec::new(),
            active: BTreeSet::new(),
            cones: BTreeMap::new(),
        };
        walk.run(params)?;
        // Include late siblings even if the last cycle check was nested.
        let replace_cache =
            !walk.next.rebuilt.is_empty() || old.is_none_or(|b| b.top != walk.next.top);
        if replace_cache {
            walk.transfer();
        }
        let mut result = walk.next;
        result.notices = result.collect_notices();
        let bound = start.map(|_| Instant::now());

        // A reused top means every reachable dependency was reused too. Track
        // constraints independently: board edits must never discard RTL.
        let mut inputs = files.to_vec();
        inputs.sort_unstable();
        inputs.dedup();
        let same_files = old.is_some_and(|b| {
            b.external
                .iter()
                .map(|(p, t)| (p.as_str(), t.as_str()))
                .eq(inputs.iter().copied())
        });
        let previous =
            old.filter(|b| same_files && b.top == result.top && result.rebuilt.is_empty());
        if let Some(hit) = previous {
            result.timing = hit.timing.clone();
        } else {
            let checked = timing::check_project(&result, &inputs).map_err(|e| {
                locate(e, top_path)
                    .in_instance(&result.top, &result.root().design.parameter_values())
            })?;
            result.timing = Arc::new(checked);
            result.timing_rebound = true;
        }
        if let (Some(times), Some(start), Some(bound)) = (profile, start, bound) {
            times.hardware = bound - start;
            times.timing = bound.elapsed();
        }
        // Only publish a snapshot once both layers are valid.
        result.external = if let Some(previous) = old.filter(|_| same_files) {
            previous.external.clone()
        } else {
            Arc::new(
                inputs
                    .into_iter()
                    .map(|(p, t)| (p.to_owned(), t.to_owned()))
                    .collect(),
            )
        };
        self.replay = if !sources.libraries.is_empty() {
            ReplayArgs::Ineligible
        } else if params.is_empty() {
            ReplayArgs::Defaults
        } else if result.root().design.matches_parameters(params) {
            ReplayArgs::AllExplicit
        } else {
            ReplayArgs::Ineligible
        };
        // Keep the last good table intact until both checks succeed.
        // Importing an unchanged top skipped even copying that table.
        if replace_cache {
            if !walk.cones.is_empty() {
                connections::bound(&mut walk.cones, &result);
            }
            self.cones = walk.cones;
        }
        Ok(self.previous.insert(result))
    }
}

struct Request {
    site: Name,
    module: Name,
    args: crate::elab::Arguments,
}

struct Frame {
    #[cfg(feature = "named-data")]
    type_arguments: Option<Box<crate::elab::Payloads>>,
    #[cfg(feature = "static-generate")]
    expanded: Option<Expanded>,
    builder: Builder,
    symbol: String,
    path: String,
    call_at: Option<Span>,
    source: Arc<Source>,
    requests: std::vec::IntoIter<Request>,
    children: BTreeMap<String, String>,
}

struct Walk<'a> {
    source_bindings: bool,
    #[cfg(feature = "named-data")]
    words: Option<&'a BTreeMap<String, crate::ir::Type>>,
    programs: constant::Programs,
    eval_cost: constant::Cost,
    #[cfg(feature = "static-generate")]
    budget: Budget,
    next: Build,
    old: Option<&'a Build>,
    clean: BTreeSet<String>,
    stack: Vec<Frame>,
    active: BTreeSet<String>,
    prior: &'a connections::Summaries,
    transferred: usize,
    cones: connections::Summaries,
}

impl Walk<'_> {
    /// Explicit postorder traversal also covers long chains and diamonds.
    fn run(&mut self, params: &Parameters) -> Result<()> {
        let top = self.next.top.clone();
        let source = self.next.sources[&top].clone();
        self.enter(source.clone(), top, params, None)
            .map_err(|e| locate(e, &source.path).in_instance(&self.next.top, params))?;
        while let Some(parent) = self.stack.last_mut() {
            if let Some(call) = parent.requests.next() {
                let path = format!("{}.{}", parent.path, call.site.text);
                let from = parent.source.path.clone();
                let at = call.site.at;
                let name = &call.module.text;
                let child = self.next.sources.get(name).cloned().ok_or_else(|| {
                    locate(
                        parent
                            .source
                            .scope
                            .missing_module(&call.module, &path)
                            .in_instance(&path, &call.args.values),
                        &from,
                    )
                })?;
                if self.active.contains(name) {
                    return Err(locate(
                        Error::new(
                            at,
                            "E_CYCLE",
                            format!("recursive instance {path} -> {name}"),
                        )
                        .in_instance(&path, &call.args.values)
                        .related(&child.path, child.parse()?.name.at),
                        &from,
                    ));
                }
                let parent_index = self.stack.len() - 1;
                let symbol = self
                    .enter(child.clone(), path.clone(), &call.args.values, Some(&call))
                    .map_err(|e| {
                        let mut e = locate(e, &child.path);
                        e.message
                            .push_str(&format!(" at {path} ({from}:{}:{})", at.line, at.column));
                        e.related(&from, at).in_instance(&path, &call.args.values)
                    })?;
                self.stack[parent_index]
                    .children
                    .insert(call.site.text, symbol);
            } else {
                let frame = self.stack.pop().expect("unfinished definition");
                let source = frame.source.clone();
                let path = frame.path.clone();
                let call_at = frame.call_at;
                self.finish(frame).map_err(|mut e| {
                    if let Some((parent, at)) = self.stack.last().zip(call_at) {
                        e.message.push_str(&format!(
                            " in instance {path} called from {}:{}:{}",
                            parent.source.path, at.line, at.column
                        ));
                        e = e.related(&parent.source.path, at);
                    }
                    locate(e, &source.path)
                })?;
            }
        }
        Ok(())
    }

    fn try_reuse(&mut self, old: &Build, previous: &str, symbol: &str) -> bool {
        let start = self.next.order.len();
        self.next.import(old, previous, symbol);
        // Reuse pays for the same logical work. Retry a subtree in source
        // order on overflow, to recover the exact cold-build error and path.
        let mut eval_cost = self.eval_cost;
        #[cfg(feature = "static-generate")]
        let mut budget = self.budget;
        for key in &self.next.order[start..] {
            let def = &self.next.definitions[key];
            let exhausted = eval_cost
                .charge_project(def.eval_cost, def.design.at)
                .is_err();
            #[cfg(feature = "static-generate")]
            let exhausted = exhausted
                || def
                    .expansion_cost
                    .is_some_and(|used| budget.charge(used, def.design.at).is_err());
            if exhausted {
                for symbol in self.next.order.drain(start..) {
                    self.next.reused.pop();
                    self.next.definitions.remove(&symbol);
                    self.next.rendered.remove(&symbol);
                }
                return false;
            }
        }
        self.eval_cost = eval_cost;
        #[cfg(feature = "static-generate")]
        {
            self.budget = budget;
        }
        true
    }

    // Visit each reused definition only once, and only after a forward
    // reference needs its summary or a successful traversal is complete.
    fn transfer(&mut self) {
        let Some(old) = self.old else { return };
        for key in &self.next.reused[self.transferred..] {
            if let Some(summary) = self.prior.get(key) {
                let def = &self.next.definitions[key];
                if Arc::ptr_eq(def, &old.definitions[key]) {
                    self.cones.insert(key.clone(), Arc::clone(summary));
                }
            }
        }
        self.transferred = self.next.reused.len();
    }

    fn enter(
        &mut self,
        source: Arc<Source>,
        path: String,
        params: &Parameters,
        caller: Option<&Request>,
    ) -> Result<String> {
        let m = source.parse()?;
        #[cfg(feature = "named-data")]
        let probe;
        #[cfg(feature = "named-data")]
        let payloads = match (caller, self.words) {
            (Some(call), _) => call.args.payloads.as_deref(),
            (None, Some(words)) if !words.is_empty() => {
                probe = words
                    .iter()
                    .map(|(name, ty)| Ok((name.clone(), crate::ir::Layout::word(*ty, m.name.at)?)))
                    .collect::<Result<_>>()?;
                Some(&probe)
            }
            _ => None,
        };
        let mut builder = Builder::start_in(
            &source.path,
            m,
            params,
            #[cfg(feature = "named-data")]
            payloads,
            &mut self.programs,
            &source.checked,
        )?;
        let top = self.stack.is_empty();
        let specialized = || {
            let mut key = m.name.text.clone();
            for (name, _) in &m.params {
                let name = &name.text;
                if let Some(value) = builder.design.bool_parameters.get(name) {
                    write!(key, "${name}${value}").unwrap();
                } else {
                    write!(key, "${name}${}", builder.design.parameters[name]).unwrap();
                }
            }
            #[cfg(feature = "named-data")]
            for formal in m.type_parameters() {
                let layout = &payloads.unwrap()[&formal.text];
                use std::hash::{DefaultHasher, Hash, Hasher};
                // Keep emitted identifiers compact even for nested records.
                // A tag alone is not sufficient for reusing a specialization.
                let mut tag = DefaultHasher::new();
                layout.hash(&mut tag);
                write!(
                    key,
                    "${}${}${:016x}",
                    formal.text,
                    layout.name,
                    tag.finish()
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
        #[cfg(feature = "named-data")]
        if payloads.is_some() {
            for previous in std::iter::once(&self.next).chain(self.old) {
                if previous
                    .definitions
                    .get(&symbol)
                    .is_some_and(|d| d.type_arguments.as_deref() != payloads)
                {
                    return Err(Error::new(
                        m.name.at,
                        "E_LIMIT",
                        "ambiguous payload specialization key",
                    ));
                }
            }
        }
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
            if self.clean.contains(previous)
                && old.definitions[previous]
                    .design
                    .same_parameters(&builder.design)
                && self.try_reuse(old, previous, &symbol)
            {
                return Ok(symbol);
            }
        }
        builder.images = Arc::clone(&self.next.images);
        builder.prepare(m)?;
        #[cfg(feature = "static-generate")]
        let expanded = builder.expand(m, &path, &mut self.budget)?;
        #[cfg(feature = "static-generate")]
        let m = expanded.as_ref().map_or(m, |e| &e.module);
        let mut requests = Vec::new();
        let mut names = BTreeMap::new();
        for binding in m.blocks.iter().flat_map(|b| &b.bindings) {
            if let Binding::Instance(call) = binding {
                if let Some(previous) = names.insert(&call.name.text, call.name.at) {
                    return Err(Error::new(
                        call.name.at,
                        "E_DUP",
                        format!("duplicate instance {}", call.name.text),
                    )
                    .related(&source.path, previous)
                    .in_instance(&path, &builder.design.parameter_values()));
                }
                requests.push(Request {
                    site: call.name.clone(),
                    module: source.scope.resolve(&call.module).map_err(|e| {
                        e.in_instance(
                            &format!("{path}.{}", call.name.text),
                            &builder.design.parameter_values(),
                        )
                    })?,
                    args: builder.arguments(call).map_err(|mut e| {
                        let instance = format!("{path}.{}", call.name.text);
                        e.message.push_str(&format!(" at {instance}"));
                        e.context_mut().instance = Some(instance);
                        e
                    })?,
                });
            }
        }
        self.active.insert(m.name.text.clone());
        self.stack.push(Frame {
            #[cfg(feature = "static-generate")]
            expanded,
            builder,
            symbol: symbol.clone(),
            path,
            call_at: caller.map(|request| request.site.at),
            #[cfg(feature = "named-data")]
            type_arguments: payloads.cloned().map(Box::new),
            source,
            requests: requests.into_iter(),
            children: BTreeMap::new(),
        });
        Ok(symbol)
    }

    fn finish(&mut self, frame: Frame) -> Result<()> {
        let m = frame.source.parse()?;
        #[cfg(feature = "static-generate")]
        let expansion_cost = frame.expanded.as_ref().map(|e| e.used);
        #[cfg(feature = "static-generate")]
        let expanded = frame.expanded.map(|item| item.module);
        #[cfg(not(feature = "static-generate"))]
        let expanded: Option<Box<Module>> = None;
        let m = expanded.as_deref().unwrap_or(m);
        let mut builder = frame.builder;
        #[cfg(feature = "named-data")]
        if frame.type_arguments.is_some() {
            for item in m.blocks.iter().flat_map(|b| &b.bindings) {
                if let Binding::Instance(call) = item {
                    let child = &self.next.definitions[&frame.children[&call.name.text]];
                    if !child.port_templates.is_empty() {
                        builder.forward_payloads(call, &child.port_templates);
                    }
                }
            }
        }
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
        builder.bind_domains(m, &frame.path, &children)?;
        #[cfg(feature = "interfaces")]
        let connected = builder
            .connect(m, &children)
            .map_err(|e| e.in_instance(&frame.path, &builder.design.parameter_values()))?;
        #[cfg(feature = "interfaces")]
        let m = connected.as_deref().unwrap_or(m);
        let unverified = builder.unverified;
        let crate::elab::Checked {
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            views,
            design,
            constants,
            eval_cost,
            verification,
        } = builder.finish(m, &frame.path, &children, self.source_bindings)?;
        #[cfg(feature = "named-data")]
        let (design, port_templates) = {
            let mut design = design;
            let templates = if frame.type_arguments.is_some() {
                crate::elab::publish(&mut design)
            } else {
                Default::default()
            };
            (design, templates)
        };
        self.eval_cost
            .charge_project(eval_cost, design.at)
            .map_err(|e| e.in_instance(&frame.path, &design.parameter_values()))?;
        let forward = connections::has_forward(&design);
        if forward {
            self.transfer();
            connections::check(&self.next, &design, &frame.path, &mut self.cones)
                .map_err(|e| e.in_instance(&frame.path, &design.parameter_values()))?;
        }
        self.active.remove(&design.module);
        let release_domains = rtl::release_domains(&design, |call, key| {
            self.next.definitions[&call.definition]
                .release_domains
                .contains(key)
        });
        #[cfg(feature = "interfaces")]
        let expanded = connected.or(expanded);
        self.next.definitions.insert(
            frame.symbol.clone(),
            Arc::new(Definition {
                #[cfg(all(feature = "named-data", feature = "static-generate"))]
                views: (!views.signals.is_empty()).then(|| Box::new(views)),
                #[cfg(feature = "named-data")]
                type_arguments: frame.type_arguments,
                #[cfg(feature = "named-data")]
                port_templates,
                eval_cost,
                #[cfg(feature = "static-generate")]
                expansion_cost,
                expanded_pins: expanded.map(|module| Arc::new(expanded_pins(*module))),
                graph: Arc::new(DefinitionIr { design }),
                unverified,
                constants,
                verification,
                forward,
                release_domains,
                simulation: OnceLock::new(),
                fragment: OnceLock::new(),
            }),
        );
        self.next
            .rendered
            .insert(frame.symbol.clone(), Renders::default());
        self.next.rebuilt.push(frame.symbol.clone());
        self.next.order.push(frame.symbol);
        Ok(())
    }
}
