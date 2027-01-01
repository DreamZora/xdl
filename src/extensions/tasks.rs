//! Only the explicit task command can instantiate a schema-2 recipe. Ordinary
//! package loading validates every reference without resolving any executable.
use super::{registry::identifier, Registry};
use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Task {
    pub alias: Option<String>,
    // A locked file ID, not a path to a plugin.
    pub physical: Option<String>,
    #[serde(default)]
    pub defaults: BTreeMap<String, u64>,
    #[serde(default)]
    pub identifiers: BTreeMap<String, String>,
    #[serde(default)]
    pub optional_inputs: BTreeMap<String, String>,
    #[serde(default)]
    pub transient: BTreeSet<String>,
    #[serde(default)]
    pub data: bool,
    #[serde(default)]
    pub sha256: BTreeMap<String, String>,
    pub steps: Vec<Step>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Step {
    pub tool: String,
    pub args: Vec<String>,
    #[serde(default)]
    pub parameters: bool,
    #[serde(default)]
    pub libraries: bool,
    #[serde(default)]
    pub env: BTreeMap<String, String>,
    #[serde(default)]
    pub outputs: Vec<String>,
    pub stdout: Option<String>,
    pub expect: Option<String>,
    #[serde(default)]
    pub contains: BTreeMap<String, Vec<String>>,
}

impl Step {
    pub(crate) fn products(&self) -> impl Iterator<Item = &String> {
        self.outputs.iter().chain(&self.stdout)
    }
}

fn tool_id(name: &str) -> bool {
    identifier(&name.replace('-', "_")) && !name.starts_with('-')
}

// A simple Verilog identifier occupies exactly one argv element. In particular,
// an embedded '$' must never be interpreted as part of an EDA command string.
pub(crate) fn simple_identifier(value: &str) -> bool {
    let mut chars = value.bytes();
    chars
        .next()
        .is_some_and(|c| c == b'_' || c.is_ascii_alphabetic())
        && chars.all(|c| c == b'_' || c == b'$' || c.is_ascii_alphanumeric())
}

pub(crate) fn local_name(name: &str) -> bool {
    !name.is_empty()
        && name != "."
        && name != ".."
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}

// Never split words or expand the replacement text. A standalone path is
// always one argv entry, even if it contains spaces. Embedded paths can be
// part of a tool's own command language, so accept only plain path tokens.
pub(crate) fn expand(
    text: &str,
    mut lookup: impl FnMut(&str, &str) -> Result<String, String>,
) -> Result<String, String> {
    if text.contains('\0') {
        return Err("NUL in task argument".into());
    }
    let mut rest = text;
    let mut result = String::new();
    while let Some((prefix, tail)) = rest.split_once("${") {
        let (reference, suffix) = tail.split_once('}').ok_or("unterminated task reference")?;
        let (role, id) = reference
            .split_once('.')
            .ok_or_else(|| format!("invalid reference {reference}"))?;
        let value = lookup(role, id)?;
        if (text.len() != reference.len() + 3)
            && !value
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"._/+-".contains(&c))
        {
            return Err(format!(
                "pass {reference} as a separate argument, not embedded in {text:?}"
            ));
        }
        result.push_str(prefix);
        result.push_str(&value);
        rest = suffix;
    }
    result.push_str(rest);
    Ok(result)
}

impl Task {
    /// Task compatibility and physical preflight must agree on references,
    /// including paths passed to another executable or through an environment.
    pub(crate) fn references(&self) -> Result<BTreeSet<String>, String> {
        let mut required = BTreeSet::new();
        for step in &self.steps {
            if step.tool != "xumi" {
                required.insert(format!("tool.{}", step.tool));
            }
            for argument in step
                .args
                .iter()
                .chain(step.env.values())
                .chain(&step.expect)
            {
                expand(argument, |kind, id| {
                    if kind != "file" {
                        required.insert(format!("{kind}.{id}"));
                    }
                    Ok(String::new())
                })?;
            }
        }
        Ok(required)
    }

    pub(super) fn validate(
        &self,
        name: &str,
        files: &BTreeMap<String, PathBuf>,
    ) -> Result<(), String> {
        if !identifier(name)
            || self.alias.as_deref().is_some_and(|a| !identifier(a))
            || self.steps.is_empty()
        {
            return Err("expected a task name and at least one step".into());
        }
        if self
            .physical
            .as_ref()
            .is_some_and(|id| !files.contains_key(id))
        {
            return Err("physical requires an explicit package file ID".into());
        }
        let mut outputs = BTreeSet::new();
        let mut inputs = BTreeSet::new();
        let mut params = BTreeSet::new();
        for step in &self.steps {
            if !tool_id(&step.tool) || (step.parameters || step.libraries) && step.tool != "xumi" {
                return Err(format!(
                    "invalid tool or Xumi option forwarding: {}",
                    step.tool
                ));
            }
            if step.tool == "xumi"
                && !step.args.first().is_some_and(|op| {
                    !matches!(op.as_str(), "extensions" | "process") && !op.starts_with('-')
                })
            {
                return Err(
                    "expected a Xumi design or operation, not another task or process".into(),
                );
            }
            if step.tool == "xumi" {
                if step.args[0] == "physical"
                    && !matches!(
                        step.args.get(1).map(String::as_str),
                        Some("check" | "restore")
                    )
                {
                    return Err("a task cannot select another physical task".into());
                }
                if self
                    .identifiers
                    .keys()
                    .any(|id| step.args[0].contains(&format!("${{param.{id}}}")))
                {
                    return Err("an identifier cannot select a Xumi operation".into());
                }
                for arg in step.args.windows(2) {
                    if matches!(arg[0].as_str(), "-o" | "--out")
                        && arg[1] != "."
                        && !arg[1].split('/').all(local_name)
                    {
                        return Err(format!("Xumi output must be local to the task: {}", arg[1]));
                    }
                }
            }
            for key in step.env.keys() {
                if !key.starts_with("XUMI_TASK_")
                    || !identifier(key)
                    || key.bytes().any(|c| c.is_ascii_lowercase())
                {
                    return Err(format!("invalid task environment variable {key}"));
                }
            }
            if let Some(expect) = &step.expect {
                let reference = expect.strip_prefix("${").and_then(|s| s.strip_suffix('}'));
                if !reference.is_some_and(|r| {
                    (r.starts_with("input.") || r.starts_with("file.")) && !r.contains('}')
                }) {
                    return Err("expect requires a single input or package file reference".into());
                }
            }
            for arg in step
                .args
                .iter()
                .chain(step.env.values())
                .chain(&step.expect)
            {
                expand(arg, |role, id| {
                    match role {
                        "file" if files.contains_key(id) => {}
                        "input" if identifier(id) => {
                            inputs.insert(id.to_owned());
                        }
                        "tool" if tool_id(id) => {}
                        "param" if identifier(id) => {
                            if self.identifiers.contains_key(id)
                                && arg != &format!("${{param.{id}}}")
                            {
                                return Err(format!("pass param.{id} as a separate argument"));
                            }
                            params.insert(id.to_owned());
                        }
                        _ => {
                            return Err(format!("invalid or undeclared task reference {role}.{id}"))
                        }
                    }
                    Ok(String::new())
                })?;
            }
            for path in step.products() {
                if !path.split('/').all(local_name)
                    || path == "task.json"
                    || self.physical.is_some()
                        && matches!(path.as_str(), "physical.json" | "coverage.json")
                    || !outputs.insert(path)
                {
                    return Err(format!("invalid or duplicate task output {path:?}"));
                }
            }
            for (path, terms) in &step.contains {
                if !step.products().any(|name| name == path)
                    || terms.is_empty()
                    || terms.iter().any(String::is_empty)
                {
                    return Err(format!(
                        "contains.{path} requires a step output and nonempty terms"
                    ));
                }
            }
        }
        for (id, value) in &self.identifiers {
            if !params.contains(id) || self.defaults.contains_key(id) || !simple_identifier(value) {
                return Err(format!("invalid, duplicate or unused identifiers.{id}"));
            }
        }
        for (id, file) in &self.optional_inputs {
            if !inputs.contains(id) || !files.contains_key(file) {
                return Err(format!("invalid or unused optional_inputs.{id}"));
            }
        }
        if self.transient.iter().any(|p| !outputs.contains(p)) {
            return Err("transient entries must be declared outputs".into());
        }
        for (id, digest) in &self.sha256 {
            if !inputs.contains(id)
                || digest.len() != 64
                || !digest
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
            {
                return Err(format!("invalid or unused sha256.{id}"));
            }
        }
        if let Some(id) = self.defaults.keys().find(|id| !params.contains(*id)) {
            return Err(format!("unused defaults.{id}"));
        }
        Ok(())
    }
}

pub(crate) struct Selection<'a> {
    pub name: String,
    pub task: &'a Task,
    pub files: &'a BTreeMap<String, PathBuf>,
}

impl Registry {
    pub(crate) fn task(&self, request: &str) -> Result<Selection<'_>, String> {
        let mut found = None;
        for root in &self.roots {
            let pkg = &self.packages[root];
            if request
                .split_once(':')
                .is_some_and(|(owner, id)| owner == root && pkg.legacy.contains(id))
            {
                return Err(format!(
                    "E_LEGACY: {request}: schema 1 scripts can be locked, never executed"
                ));
            }
            for (id, task) in &pkg.tasks {
                let name = format!("{root}:{id}");
                if name == request || task.alias.as_deref() == Some(request) {
                    if found.is_some() {
                        return Err(format!(
                            "E_TASK: ambiguous alias {request}; use PACKAGE:TASK"
                        ));
                    }
                    found = Some(Selection {
                        name,
                        task,
                        files: &pkg.files,
                    });
                }
            }
        }
        found.ok_or_else(|| {
            format!("E_TASK: unknown or private task {request}; specify its root with --extension")
        })
    }
}
