//! One index per checked document snapshot. Use token ordinals for source
//! identity within a preview: a name may change width, but not the token order.
mod bindings;
mod edits;
pub(super) use edits::{plan, Action, Draft};
mod outline;

use super::{offset, range, LIMIT};
use num_bigint::BigUint;
pub(super) use outline::symbols;
use outline::{File, Role};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use xdl::project::Build;

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
struct Site {
    file: usize,
    token: usize,
}

// Specialization symbols can contain local type names. Number definitions
// in first-use order from the top instead of comparing their spellings.
#[derive(PartialEq)]
struct Definition {
    file: usize,
    params: BTreeMap<String, BigUint>,
    instances: Vec<Call>,
}

#[derive(PartialEq)]
struct Call {
    token: usize,
    name: String,
    child: usize,
    inputs: BTreeMap<String, usize>,
    outputs: BTreeMap<String, String>,
    controls: BTreeMap<String, String>,
    domains: BTreeMap<String, String>,
    domain: Option<String>,
}

#[derive(Default)]
struct Links {
    targets: BTreeMap<Site, Site>,
    editable: BTreeSet<Site>,
}

impl Links {
    fn bind(&mut self, site: Site, owner: Site) -> Result<(), String> {
        if self
            .targets
            .insert(site, owner)
            .is_some_and(|old| old != owner)
        {
            return Err("ambiguous reference ownership".into());
        }
        Ok(())
    }

    fn declare(&mut self, site: Site, editable: bool) -> Result<(), String> {
        self.bind(site, site)?;
        if editable {
            self.editable.insert(site);
        }
        Ok(())
    }
}

pub(super) struct Index {
    files: Vec<File>,
    links: Links,
    graphs: Vec<Vec<Definition>>,
}

impl Index {
    pub(super) fn new(
        sources: &BTreeMap<String, String>,
        builds: &[&Build],
    ) -> Result<Self, String> {
        let files = sources
            .iter()
            .map(|(path, text)| File::new(path, text))
            .collect::<Result<Vec<_>, _>>()?;
        let mut links = Links::default();
        let graphs = bindings::collect(&files, builds, &mut links)?;
        Ok(Self {
            files,
            links,
            graphs,
        })
    }

    fn selected(&self, path: &str, params: &Value) -> Result<Option<(Site, Site)>, String> {
        let file = self
            .files
            .binary_search_by_key(&path, |f| f.path.as_str())
            .map_err(|_| "not a checked source")?;
        let source = &self.files[file];
        let pos = offset(&source.text, &params["position"])?;
        let token = source.words.partition_point(|w| w.end <= pos);
        if !source.words.get(token).is_some_and(|w| w.start <= pos) {
            return Ok(None);
        }
        let site = Site { file, token };
        Ok(self.links.targets.get(&site).map(|&target| (site, target)))
    }

    fn references(&self, target: Site) -> impl DoubleEndedIterator<Item = Site> + '_ {
        self.links
            .targets
            .iter()
            .filter_map(move |(&site, &to)| (to == target).then_some(site))
    }

    fn location(&self, site: Site, uri: &impl Fn(&str) -> String) -> Value {
        let file = &self.files[site.file];
        json!({"uri":uri(&file.path),"range":file.span(site.token)})
    }

    pub(super) fn navigate(
        &self,
        path: &str,
        params: &Value,
        definition: bool,
        uri: impl Fn(&str) -> String,
    ) -> Result<Value, String> {
        let selected = self.selected(path, params)?;
        if definition {
            return Ok(selected.map_or(Value::Null, |(_, owner)| self.location(owner, &uri)));
        }
        let include = params["context"]["includeDeclaration"]
            .as_bool()
            .ok_or("expected boolean includeDeclaration")?;
        let Some((_, owner)) = selected else {
            return Ok(json!([]));
        };
        Ok(Value::Array(
            self.references(owner)
                .filter(|&s| include || s != owner)
                .map(|s| self.location(s, &uri))
                .collect(),
        ))
    }

    fn editable(&self, path: &str, params: &Value) -> Result<(Site, Site), String> {
        self.selected(path, params)?
            .filter(|(_, target)| self.links.editable.contains(target))
            .ok_or_else(|| {
                "select a non-root module, explicit import alias or local compile-time declaration"
                    .into()
            })
    }

    pub(super) fn prepare(
        &self,
        path: &str,
        params: &Value,
    ) -> Result<(Value, Vec<String>), String> {
        let (site, target) = self.editable(path, params)?;
        let name = self.files[target.file].word(target.token);
        self.guard_unchecked(target, name)?;
        let paths = self
            .references(target)
            .map(|s| s.file)
            .collect::<BTreeSet<_>>()
            .into_iter()
            .map(|id| self.files[id].path.clone())
            .collect();
        Ok((
            json!({"range":self.files[site.file].span(site.token),"placeholder":name}),
            paths,
        ))
    }

    pub(super) fn rename(
        &self,
        path: &str,
        params: &Value,
    ) -> Result<BTreeMap<String, Vec<Value>>, String> {
        let (_, target) = self.editable(path, params)?;
        let name = params["newName"].as_str().ok_or("expected an identifier")?;
        if name == self.files[target.file].word(target.token)
            || name.contains('.')
            || !xdl::project::valid_library_key(name)
        {
            return Err("expected a different identifier".into());
        }
        if self.references(target).count().saturating_mul(name.len()) > LIMIT {
            return Err("replacement text exceeds the editor limit".into());
        }
        self.guard_unchecked(target, name)?;
        let mut changes = BTreeMap::<String, Vec<Value>>::new();
        for site in self.references(target).rev() {
            let file = &self.files[site.file];
            if !changes.contains_key(&file.path) && file.decls.keys().any(|&i| file.word(i) == name)
            {
                return Err(format!(
                    "{name} would shadow a declaration in {}",
                    file.path
                ));
            }
            changes
                .entry(file.path.clone())
                .or_default()
                .push(json!({"range":file.span(site.token),"newText":name}));
        }
        Ok(changes)
    }

    pub(super) fn verify(&self, after: &Index, path: &str, params: &Value) -> Result<(), String> {
        let (_, target) = self.editable(path, params)?;
        if self.graphs != after.graphs || self.files.len() != after.files.len() {
            return Err("rename would change a binding or instance edge".into());
        }
        if self.links.targets != after.links.targets || self.links.editable != after.links.editable
        {
            return Err("rename changed reference ownership".into());
        }
        let name = params["newName"].as_str().ok_or("expected an identifier")?;
        for (file, (a, b)) in self.files.iter().zip(&after.files).enumerate() {
            if a.path != b.path || a.words.len() != b.words.len() {
                return Err("rename changed the source inventory".into());
            }
            for token in 0..a.words.len() {
                let changed = self.links.targets.get(&Site { file, token }) == Some(&target);
                let expected = if changed { name } else { a.word(token) };
                if b.word(token) != expected {
                    return Err("rename changed unrelated tokens".into());
                }
            }
        }
        Ok(())
    }
}
