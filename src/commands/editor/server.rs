use super::{
    edit, format,
    nav::{self, Index},
    offset,
    protocol::Error,
    range,
    text::{self, Document},
    uri,
    workspace::{disk, Disk, Documents, Files, Group, Groups, Workspace},
};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::{
    project::{Build, Project},
    Span,
};

type Reply = Result<Value, Error>;

struct Analysis {
    group: Group,
    build: Option<Build>,
    issues: Vec<(String, Value)>,
}

struct Pin {
    token: String,
    versions: Value,
    disk: Disk,
    group: Group,
    build: Build,
}

struct Prepared {
    path: String,
    position: Value,
    index: Index,
    disk: Disk,
}

pub(super) struct Server {
    workspace: Workspace,
    docs: Documents,
    projects: BTreeMap<String, Project>,
    live: BTreeMap<String, Analysis>,
    pin: Option<Pin>,
    prepared: Option<Prepared>,
    versioned: bool,
    can_rename: bool,
    transactional: bool,
    serial: u64,
}

impl Server {
    pub fn new(workspace: Workspace) -> Self {
        Self {
            workspace,
            docs: Documents::new(),
            projects: BTreeMap::new(),
            live: BTreeMap::new(),
            pin: None,
            prepared: None,
            versioned: false,
            can_rename: false,
            transactional: false,
            serial: 0,
        }
    }

    pub fn initialize(&mut self, caps: &Value) -> Value {
        let edit = &caps["workspace"]["workspaceEdit"];
        self.versioned = edit["documentChanges"] == true;
        self.can_rename =
            self.versioned && caps["textDocument"]["rename"]["prepareSupport"] == true;
        self.transactional = matches!(
            edit["failureHandling"].as_str(),
            Some("transactional" | "textOnlyTransactional")
        );
        let rename = if self.can_rename {
            json!({"prepareProvider":true})
        } else {
            json!(false)
        };
        json!({"capabilities":{
            "positionEncoding":"utf-16","textDocumentSync":{"openClose":true,"change":2},
            "documentFormattingProvider":true,"documentRangeFormattingProvider":true,
            "documentSymbolProvider":true,"definitionProvider":true,"referencesProvider":true,
            "renameProvider":rename,
            "experimental":{"xumiHardwareDiff":{"pin":"xumi/hardwareBaseline","compare":"xumi/hardwareDiff","edit":"xumi/hardwareEdit"}}
        }})
    }

    fn uri(&self, path: &str) -> String {
        self.docs
            .get(path)
            .map_or_else(|| uri(path), |doc| doc.uri.clone())
    }

    fn location(&self, group: &Group, path: &str, at: Span) -> Value {
        json!({"uri":self.uri(path),"range":range(group.text(path),at)})
    }

    fn analyze(&mut self, group: Group) -> Analysis {
        let project = self.projects.entry(group.root.clone()).or_default();
        let mut issues = vec![];
        let build = match self.workspace.check(&group, project) {
            Ok(Some(build)) => {
                for n in build.notices() {
                    issues.push((
                        n.source.clone(),
                        json!({"source":"xumi","code":n.code,"severity":3,"message":n.message,
                            "range":range(group.text(&n.source),n.at),
                            "data":{"instance":n.instance,"params":n.parameters}
                        }),
                    ));
                }
                Some(build)
            }
            Ok(None) => None,
            Err(e) => {
                let path = e.source.unwrap_or_else(|| group.root.clone());
                let context = e.context.unwrap_or_default();
                let mut message = e.message;
                if let Some(instance) = &context.instance {
                    if !message.contains(instance) {
                        message = format!("{instance} — {message}")
                    }
                }
                let mut diag = json!({"source":"xumi","code":e.code,"severity":1,"message":message,
                    "range":range(group.text(&path),e.at),
                    "data":{"instance":context.instance,
                            "params":context.parameters.as_ref().unwrap_or(&group.params)}
                });
                if let Some((source, at)) = context.secondary {
                    diag["relatedInformation"] = json!([{"location":self.location(&group,&source,at),"message":"Related source"}]);
                }
                issues.push((path, diag));
                None
            }
        };
        Analysis {
            group,
            build,
            issues,
        }
    }

    fn refresh(&mut self, path: &str) -> Vec<Value> {
        let groups = self.workspace.groups(&self.docs);
        let mut affected = Files::new();
        let mut previous = std::mem::take(&mut self.live);
        let mut mark = |state: &Analysis, docs: &Documents| {
            affected.extend(
                state
                    .group
                    .members
                    .iter()
                    .filter(|p| docs.contains_key(*p))
                    .cloned(),
            );
            affected.extend(state.issues.iter().map(|(p, _)| p.clone()));
        };
        for (root, group) in groups {
            if let Some(old) = previous.remove(&root) {
                if !group.members.contains(path)
                    && group.members == old.group.members
                    && group.bindings == old.group.bindings
                {
                    self.live.insert(root, old);
                    continue;
                }
                mark(&old, &self.docs);
            }
            let state = self.analyze(group);
            mark(&state, &self.docs);
            self.live.insert(root, state);
        }
        for (root, old) in previous {
            self.projects.remove(&root);
            mark(&old, &self.docs);
        }
        affected
            .into_iter()
            .filter_map(|source| {
                let diagnostics: Vec<_> = self
                    .live
                    .values()
                    .flat_map(|s| &s.issues)
                    .filter_map(|(p, d)| (p == &source).then_some(d))
                    .collect();
                if source == path && !self.docs.contains_key(path) && diagnostics.is_empty() {
                    return None;
                }
                let mut params = json!({"uri":self.uri(&source),"diagnostics":diagnostics});
                if let Some(doc) = self.docs.get(&source) {
                    params["version"] = doc.version.into()
                }
                Some(json!({"method":"textDocument/publishDiagnostics","params":params}))
            })
            .collect()
    }

    pub fn update(&mut self, method: &str, params: &Value) -> Result<Vec<Value>, String> {
        self.prepared = None;
        let item = &params["textDocument"];
        let name = item["uri"].as_str().ok_or("expected file URI")?;
        let path = text::path_of(name)?;
        let mut result = vec![];
        let version = || item["version"].as_i64().ok_or("expected document version");
        if method == "textDocument/didOpen" {
            if !self.workspace.accepts(&path) {
                return Err("expected Xumi source, project timing or declared image".into());
            }
            if self.docs.contains_key(&path) {
                return Err("document is already open".into());
            }
            let text = item["text"].as_str().ok_or("expected text")?;
            text::check_endings(text)?;
            self.docs.insert(
                path.clone(),
                Document {
                    uri: name.into(),
                    text: text.into(),
                    version: version()?,
                },
            );
        } else {
            let doc = self
                .docs
                .get(&path)
                .filter(|doc| doc.uri == name)
                .ok_or("document is not open")?;
            if method == "textDocument/didClose" {
                if self
                    .pin
                    .as_ref()
                    .is_some_and(|pin| pin.group.members.contains(&path))
                {
                    self.pin = None
                }
                self.docs.remove(&path);
                result.push(json!({"method":"textDocument/publishDiagnostics","params":{"uri":name,"diagnostics":[]}}));
            } else {
                let next = doc.changed(version()?, &params["contentChanges"])?;
                self.docs.insert(path.clone(), next);
            }
        }
        result.extend(self.refresh(&path));
        Ok(result)
    }

    pub fn request(&mut self, method: &str, params: &Value) -> Reply {
        let item = &params["textDocument"];
        let name = item["uri"].as_str().ok_or("expected document URI")?;
        let path = text::path_of(name)?;
        let doc = self
            .docs
            .get(&path)
            .filter(|doc| doc.uri == name)
            .ok_or("document is not open")?;
        if (item.get("version").is_some() || method.starts_with("xumi/"))
            && item["version"].as_i64() != Some(doc.version)
        {
            return Err(Error::stale("expected current document version"));
        }
        let image = self.workspace.image(&path);
        match method {
            "xumi/hardwareBaseline" => self.baseline(&path),
            "xumi/hardwareDiff" => self.compare(&path, &params["baseline"]),
            "xumi/hardwareEdit" => self.edit(&path, params),
            "textDocument/prepareRename" | "textDocument/rename"
                if image || !path.ends_with(".xum") =>
            {
                Err("rename requires a Xumi source".into())
            }
            "textDocument/prepareRename" => self.prepare(&path, params),
            "textDocument/rename" => self.rename(&path, params),
            "textDocument/definition" | "textDocument/references" => {
                let definition = method == "textDocument/definition";
                if image || !path.ends_with(".xum") {
                    return Ok(if definition { Value::Null } else { json!([]) });
                }
                let (index, _) = self.index(&path, &self.docs)?;
                Ok(index.navigate(&path, params, definition, |p| self.uri(p))?)
            }
            _ if image => Ok(json!([])),
            "textDocument/documentSymbol" => Ok(nav::symbols(name, &doc.text)),
            _ => Ok(format::edits(
                &doc.text,
                params,
                method == "textDocument/rangeFormatting",
            )?),
        }
    }

    fn versions(&self, group: &Group) -> Value {
        Value::Object(
            group
                .members
                .iter()
                .filter_map(|path| {
                    self.docs
                        .get(path)
                        .map(|doc| (doc.uri.clone(), doc.version.into()))
                })
                .collect(),
        )
    }

    fn baseline(&mut self, path: &str) -> Reply {
        if !self.workspace.unchanged() {
            return Err(Error::stale("project changed; reopen workspace"));
        }
        let mut groups = self
            .workspace
            .groups(&self.docs)
            .into_values()
            .filter(|g| g.members.contains(path));
        let group = groups.next().ok_or("document has no design")?;
        if groups.next().is_some() {
            return Err("select exactly one checked design".into());
        }
        let tracked = disk(self.workspace.tracked(&group))?;
        for file in &group.members {
            if !self.docs.contains_key(file)
                && tracked[file].as_deref() != Some(group.text(file).as_bytes())
            {
                return Err(Error::stale("disk input changed while reading the design"));
            }
        }
        let root = group.root.clone();
        // Capture the edit and its diagnostics from one current build, even
        // if a closed dependency was repaired since the last notification.
        let live = self.analyze(group);
        let Some(build) = live.build.as_ref() else {
            return Err(invalid(&live).into());
        };
        guard(&tracked)?;
        self.serial += 1;
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default();
        let token = format!(
            "{:x}-{:x}-{:x}",
            now.as_nanos(),
            std::process::id(),
            self.serial
        );
        let versions = self.versions(&live.group);
        let response = json!({"baseline":token,"root":self.uri(&root),"versions":versions});
        self.pin = Some(Pin {
            token,
            versions,
            disk: tracked,
            group: live.group.clone(),
            build: build.clone(),
        });
        self.live.insert(root, live);
        Ok(response)
    }

    fn pin(&self, path: &str, token: &Value) -> Result<&Pin, Error> {
        let pin = self
            .pin
            .as_ref()
            .filter(|p| token == &p.token && p.group.members.contains(path))
            .ok_or_else(|| Error::stale("missing or stale hardware baseline"))?;
        guard(&pin.disk)?;
        Ok(pin)
    }

    fn edit(&self, path: &str, params: &Value) -> Reply {
        let pin = self.pin(path, &params["baseline"])?;
        if !self.versioned {
            return Err("hardware edits require workspaceEdit.documentChanges".into());
        }
        if pin.versions != self.versions(&pin.group) {
            return Err(Error::stale("workspace changed; pin a new baseline"));
        }
        let mut plan = params["plan"].clone();
        if plan.is_object() && plan.get("baseline").is_none() && plan.get("restore").is_none() {
            plan["baseline"] = edit::version(&pin.group, &pin.disk).into();
        }
        let mut preview = edit::preview(
            &self.workspace,
            &self.docs,
            &pin.group,
            &pin.build,
            &pin.disk,
            plan,
        )
        .map_err(|e| {
            if e.starts_with("E_STALE") {
                Error::stale(&e)
            } else {
                e.into()
            }
        })?;
        if preview.overlays.len() > 1 && !self.transactional {
            return Err("multiple files require transactional workspace edits".into());
        }
        let mut changes = vec![];
        for (path, body) in preview.overlays {
            let doc = self
                .docs
                .get(&path)
                .ok_or("open all affected documents before pinning")?;
            if self
                .live
                .iter()
                .any(|(root, a)| root != &pin.group.root && a.group.members.contains(&path))
            {
                return Err("edited source also belongs to another open project".into());
            }
            let end = json!({"line":doc.text.matches('\n').count(),
                "character":doc.text.rsplit('\n').next().unwrap().encode_utf16().count()});
            changes.push(json!({
                "textDocument":{"uri":doc.uri,"version":doc.version},
                "edits":[{"range":{"start":{"line":0,"character":0},"end":end},"newText":body}]
            }));
        }
        guard(&pin.disk)?;
        preview.report["documentChanges"] = Value::Array(changes);
        Ok(preview.report)
    }

    fn compare(&self, path: &str, token: &Value) -> Reply {
        let pin = self.pin(path, token)?;
        let root = &pin.group.root;
        let state = self
            .live
            .get(root)
            .ok_or_else(|| Error::stale("design closed"))?;
        let diagnostics: Vec<_> = state
            .issues
            .iter()
            .map(|(path, item)| json!({"uri":self.uri(path),"diagnostic":item}))
            .collect();
        let mut result = json!({"baseline":pin.token,"root":self.uri(root),"baselineVersions":pin.versions,
            "versions":self.versions(&pin.group),"diagnostics":diagnostics});
        let Some(build) = &state.build else {
            result["status"] = json!("invalid");
            return Ok(result);
        };
        if pin.group.members != state.group.members || pin.group.bindings != state.group.bindings {
            return Err(Error::stale("design inputs changed; pin a new baseline"));
        }
        let mut diff = crate::diff::compare(&pin.build, build)?;
        for change in diff["changes"].as_array_mut().unwrap() {
            for (side, group) in [("old", &pin.group), ("new", &state.group)] {
                let item = &mut change[side];
                if let Some(source) = item["source"].as_str() {
                    let column = item["column"].as_u64().unwrap() as usize;
                    let at = Span {
                        line: item["line"].as_u64().unwrap() as usize,
                        column,
                        end_column: item["end_column"]
                            .as_u64()
                            .map_or(column + 1, |n| n as usize),
                    };
                    item["location"] = self.location(group, source, at);
                }
            }
        }
        guard(&pin.disk)?;
        result["status"] = json!("ok");
        result["edit"] = json!({"rebuilt":build.rebuilt,"reused":build.reused,"timingRebound":build.timing_rebound});
        result["diff"] = diff;
        Ok(result)
    }

    fn index(&self, path: &str, docs: &Documents) -> Result<(Index, Files), String> {
        let mut groups: Groups = self.workspace.groups(docs);
        let mut members = Files::from([path.into()]);
        let mut selected = BTreeMap::new();
        // The same imported member can have multiple open callers.
        while let Some(key) = groups
            .iter()
            .find_map(|(root, g)| (!members.is_disjoint(&g.members)).then(|| root.clone()))
        {
            let group = groups.remove(&key).unwrap();
            members.extend(group.members.iter().cloned());
            selected.insert(key, group);
        }
        let mut builds = vec![];
        let mut sources = BTreeMap::new();
        let mut tracked = Files::new();
        for group in selected.into_values() {
            let build = self
                .workspace
                .check(&group, &mut Project::default())
                .map_err(|e| format!("{}: {}", e.code, e.message))?
                .ok_or("open an importing module")?;
            builds.push(build);
            tracked.extend(self.workspace.tracked(&group));
            sources.extend(group.sources);
        }
        let index = Index::new(&sources, &builds.iter().collect::<Vec<_>>())?;
        Ok((index, tracked))
    }

    fn prepare(&mut self, path: &str, params: &Value) -> Reply {
        self.prepared = None;
        if !self.can_rename {
            return Err("rename requires prepareSupport and workspaceEdit.documentChanges".into());
        }
        if !self.workspace.unchanged() {
            return Err(Error::stale("project changed; reopen workspace"));
        }
        let (index, tracked) = self.index(path, &self.docs)?;
        let (response, files) = index.prepare(path, params)?;
        if files.iter().any(|p| !self.docs.contains_key(p)) {
            return Err("open all affected documents before rename".into());
        }
        if files.len() > 1 && !self.transactional {
            return Err("multiple files require transactional workspace edits".into());
        }
        self.workspace
            .rename_allowed(&self.docs, &files, &tracked)?;
        self.prepared = Some(Prepared {
            path: path.into(),
            position: params["position"].clone(),
            index,
            disk: disk(tracked)?,
        });
        Ok(response)
    }

    fn rename(&mut self, path: &str, params: &Value) -> Reply {
        let prepared = self
            .prepared
            .take()
            .filter(|p| p.path == path && p.position == params["position"])
            .ok_or_else(|| Error::stale("prepareRename required on current selection"))?;
        guard(&prepared.disk)?;
        let mut docs = self.docs.clone();
        let mut changes = vec![];
        let by_file = prepared.index.rename(path, params)?;
        for (file, edits) in &by_file {
            let doc = docs.get_mut(file).ok_or("document closed during rename")?;
            for edit in edits {
                let start = offset(&doc.text, &edit["range"]["start"])?;
                let end = offset(&doc.text, &edit["range"]["end"])?;
                doc.text
                    .replace_range(start..end, edit["newText"].as_str().unwrap());
            }
            changes
                .push(json!({"textDocument":{"uri":doc.uri,"version":doc.version},"edits":edits}));
        }
        let (after, tracked) = self.index(path, &docs)?;
        prepared.index.verify(&after, path, params)?;
        self.workspace.rename_allowed(
            &self.docs,
            &by_file.into_keys().collect::<Vec<_>>(),
            &tracked,
        )?;
        guard(&prepared.disk)?;
        Ok(json!({"documentChanges":changes}))
    }
}

fn invalid(state: &Analysis) -> String {
    if let Some((path, item)) = state.issues.first() {
        format!("{path}: {}: {}", item["code"], item["message"])
    } else {
        "select a checked module, not a library".into()
    }
}

fn guard(snapshot: &Disk) -> Result<(), Error> {
    if disk(snapshot.keys().cloned()).as_ref() != Ok(snapshot) {
        return Err(Error::stale("disk inputs changed; refresh the snapshot"));
    }
    Ok(())
}
