use super::super::operand_after;
use super::{Call, Definition, File, Index, Links, Role, Site};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use xumi::ir::Op;
use xumi::project::{source_path, Build};
use xumi::syntax::{self, Header};

#[derive(Default)]
struct Checked {
    module: usize,
    // Multiple expanded instances can share a single template declaration.
    calls: BTreeMap<usize, usize>,
    reads: BTreeSet<usize>,
    arrays: BTreeSet<usize>,
}

fn file_id(files: &[File], path: &str) -> Result<usize, String> {
    files
        .binary_search_by_key(&path, |f| f.path.as_str())
        .map_err(|_| format!("missing checked source {path}"))
}

fn graph(
    files: &[File],
    build: &Build,
    checked: &mut BTreeMap<usize, Checked>,
) -> Result<Vec<Definition>, String> {
    for (path, text) in build.source_files() {
        if files[file_id(files, path)?].text != text {
            return Err(format!("source changed: {path}"));
        }
    }
    let mut order = vec![build.top.as_str()];
    let mut numbers = BTreeMap::from([(build.top.as_str(), 0)]);
    let mut result = vec![];
    while result.len() < order.len() {
        let design = &build.definitions[order[result.len()]].design;
        let file = file_id(files, &design.source)?;
        let src = &files[file];
        let info = checked.entry(file).or_default();
        info.module = src.index(design.at).ok_or("missing module location")?;
        let mut instances = vec![];
        for call in &design.instances {
            let child = *numbers.entry(&call.definition).or_insert_with(|| {
                order.push(&call.definition);
                order.len() - 1
            });
            let child_file = file_id(files, &build.definitions[&call.definition].design.source)?;
            let i = src.index(call.at).ok_or("missing instance location")?;
            if info
                .calls
                .insert(i, child_file)
                .is_some_and(|old| old != child_file)
            {
                return Err("ambiguous instance ownership".into());
            }
            instances.push(Call {
                token: i,
                name: call.name.clone(),
                child,
                inputs: call.inputs.clone(),
                outputs: call.outputs.clone(),
                controls: call.controls.clone(),
                domains: call.domains.clone(),
                domain: call.domain.clone(),
            });
        }
        #[cfg(feature = "named-data")]
        for signal in &design.signals {
            if design
                .layouts
                .get(&signal.name)
                .is_some_and(|layout| matches!(layout.body, xumi::ir::LayoutBody::Array { .. }))
            {
                if let Some(i) = src.index(signal.at).filter(|&i| src.word(i) == signal.name) {
                    info.arrays.insert(i);
                }
            }
        }
        for node in &design.nodes {
            if matches!(node.op, Op::Ref(_)) {
                if let Some(i) = src.index(node.at) {
                    info.reads.insert(i);
                }
            }
        }
        result.push(Definition {
            file,
            params: design.parameter_values(),
            instances,
        });
    }
    Ok(result)
}

pub(super) fn collect(
    files: &[File],
    builds: &[&Build],
    links: &mut Links,
) -> Result<Vec<Vec<Definition>>, String> {
    let mut checked = BTreeMap::new();
    let graphs = builds
        .iter()
        .map(|b| graph(files, b, &mut checked))
        .collect::<Result<Vec<_>, _>>()?;
    for (file, src) in files.iter().enumerate() {
        let here = |token| Site { file, token };
        let Some(info) = checked.get(&file) else {
            // Include public and private member declarations. Their names
            // alone do not distinguish two libraries exporting the same name.
            if let Ok(Header::Library { members, .. }) = syntax::header(&src.text) {
                let parent = Path::new(&src.path)
                    .parent()
                    .ok_or("missing library directory")?;
                for member in members {
                    let dest = source_path(
                        parent
                            .join(member.path.text)
                            .to_str()
                            .ok_or("invalid member path")?,
                    );
                    let child = file_id(files, &dest)?;
                    if let Some(target) = checked.get(&child) {
                        let token = src.index(member.name.at).ok_or("missing library member")?;
                        links.bind(
                            here(token),
                            Site {
                                file: child,
                                token: target.module,
                            },
                        )?;
                    }
                }
            }
            continue;
        };
        let root = graphs.iter().any(|graph| graph[0].file == file);
        links.declare(here(info.module), !root)?;
        let mut excluded = BTreeSet::new();
        let mut type_args = BTreeSet::new();
        for (&i, &child) in &info.calls {
            let (qualifier, callee) = src.callee(i)?;
            if let Some(alias) = qualifier {
                let owner = [Role::Alias, Role::Import]
                    .into_iter()
                    .find_map(|role| src.declaration(role, src.word(alias)))
                    .ok_or("missing import")?;
                links.bind(here(alias), here(owner))?;
                excluded.insert(alias);
            }
            let target = checked[&child].module;
            if files[child].word(target) != src.word(callee) {
                return Err("module spelling differs from binding".into());
            }
            links.bind(
                here(callee),
                Site {
                    file: child,
                    token: target,
                },
            )?;
            excluded.insert(callee);
            for (key, value) in src.arguments(callee) {
                if let Some(token) = files[child].declaration(Role::TypeParam, src.word(key)) {
                    links.bind(here(key), Site { file: child, token })?;
                    type_args.insert(value);
                }
            }
        }
        for (&i, decl) in &src.decls {
            if decl.role == Role::Instance && !info.calls.contains_key(&i) {
                let (alias, callee) = src.callee(i)?;
                excluded.extend(alias);
                excluded.insert(callee);
            }
        }
        locals(file, src, info, links, excluded, type_args)?;
        connections(file, files, info, links)?;
    }
    Ok(graphs)
}

impl File {
    fn skip_indices(&self, mut i: usize) -> usize {
        while self.word(i) == "[" {
            let mut depth = 1;
            i += 1;
            while depth > 0 && i < self.words.len() {
                match self.word(i) {
                    "[" => depth += 1,
                    "]" => depth -= 1,
                    _ => {}
                }
                i += 1;
            }
        }
        i
    }

    pub(super) fn callee(&self, i: usize) -> Result<(Option<usize>, usize), String> {
        let eq = self.skip_indices(i + 1);
        if self.word(eq) != "=" {
            return Err("unknown instance syntax".into());
        }
        let alias = (self.word(eq + 2) == ".").then_some(eq + 1);
        let target = if alias.is_some() { eq + 3 } else { eq + 1 };
        if self.word(target).is_empty() {
            return Err("missing instance type".into());
        }
        Ok((alias, target))
    }

    // A type argument has two independent identities: its label
    // belongs to the child, while its value belongs to the caller.
    fn arguments(&self, callee: usize) -> Vec<(usize, usize)> {
        let mut result = vec![];
        if self.word(callee + 1) != "[" {
            return result;
        }
        let mut depth = 1;
        for i in callee + 2..self.words.len() {
            match self.word(i) {
                "[" | "(" => depth += 1,
                "]" | ")" => {
                    depth -= 1;
                    if depth == 0 {
                        break;
                    }
                }
                "=" if depth == 1 => result.push((i - 1, i + 1)),
                _ => {}
            }
        }
        result
    }

    fn endpoint(&self, i: usize) -> (Option<usize>, usize) {
        let end = self.skip_indices(i + 1);
        if self.word(end) == "." {
            (Some(i), end + 1)
        } else {
            (None, i)
        }
    }
}

fn connections(
    file: usize,
    files: &[File],
    info: &Checked,
    links: &mut Links,
) -> Result<(), String> {
    let src = &files[file];
    let here = |token| Site { file, token };
    let mut instances = BTreeMap::new();
    for (&i, &target) in &info.calls {
        instances
            .entry(src.word(i))
            .and_modify(|v| *v = None)
            .or_insert(Some((i, target)));
    }
    for i in info.module + 1..src.words.len() {
        if src.word(i) != "connect" {
            continue;
        }
        let left = src.endpoint(i + 1);
        let arrow = left.1 + 1;
        if src.word(arrow) != "-" || src.word(arrow + 1) != ">" {
            continue;
        }
        let right = src.endpoint(arrow + 2);
        // An active connection produces a read at the sending endpoint.
        // A matching instance name in an unselected branch is insufficient.
        if !info.reads.contains(&left.1) && !info.reads.contains(&right.1) {
            continue;
        }
        for (instance, port) in [left, right] {
            let owner = if let Some(base) = instance {
                let Some(&Some((decl, child))) = instances.get(src.word(base)) else {
                    continue;
                };
                links.declare(here(decl), false)?;
                links.bind(here(base), here(decl))?;
                child
            } else {
                file
            };
            if let Some(token) = files[owner].declaration(Role::Endpoint, src.word(port)) {
                links.bind(here(port), Site { file: owner, token })?;
            }
        }
    }
    Ok(())
}

impl Index {
    // Inactive branches and unused library members may still contain calls.
    // Never return edits covering only the active subset of such a reference.
    pub(super) fn guard_unchecked(&self, target: Site, name: &str) -> Result<(), String> {
        let role = self.files[target.file].decls[&target.token].role;
        if !matches!(role, Role::Module | Role::Alias | Role::Type) {
            return Ok(());
        }
        for (file, src) in self.files.iter().enumerate() {
            if role != Role::Module && file != target.file {
                continue;
            }
            for (&i, decl) in &src.decls {
                if decl.role != Role::Instance {
                    continue;
                }
                let (alias, callee) = src.callee(i)?;
                if self.links.targets.contains_key(&Site {
                    file,
                    token: callee,
                }) {
                    continue;
                }
                let potential = match role {
                    Role::Module => src.word(callee) == name,
                    Role::Alias => alias.is_some_and(|a| src.word(a) == name),
                    _ => src
                        .arguments(callee)
                        .iter()
                        .any(|&(_, arg)| src.word(arg) == name),
                };
                if potential {
                    return Err(format!("unchecked potential reference in {}", src.path));
                }
            }
        }
        Ok(())
    }
}

// Distinguish call labels, record fields and function-private names from
// module constants. Gather declarations first because types and functions
// may be referenced before their bodies.
fn locals(
    file: usize,
    src: &File,
    info: &Checked,
    links: &mut Links,
    mut excluded: BTreeSet<usize>,
    mut type_args: BTreeSet<usize>,
) -> Result<(), String> {
    use Role::*;
    let here = |token| Site { file, token };
    let word = |i| src.word(i);
    let mut constants = BTreeMap::new();
    let mut types = BTreeMap::new();
    let mut functions = BTreeMap::new();
    let mut hardware_functions = BTreeMap::new();
    let mut parameters = BTreeMap::new();
    let mut interfaces = BTreeMap::new();
    let mut shadows = BTreeSet::new();
    let mut arrays = info
        .arrays
        .iter()
        .map(|&i| (word(i), i))
        .collect::<BTreeMap<_, _>>();
    let mut scopes = BTreeMap::new();
    let mut private = BTreeMap::new();
    for (&i, decl) in &src.decls {
        let name = word(i);
        excluded.insert(i);
        if arrays.get(name).is_some_and(|&j| i != j) {
            arrays.remove(name);
        }
        let function = decl
            .block
            .filter(|b| src.decls.get(b).is_some_and(|d| d.role == ConstFn));
        match decl.role {
            Alias | Import | Endpoint => links.declare(here(i), decl.role == Alias)?,
            Type | TypeParam => {
                links.declare(here(i), decl.role == Type)?;
                types.insert(name, i);
                if decl.role == TypeParam {
                    excluded.insert(i + 2);
                } else {
                    excluded.insert(i - 1);
                }
            }
            FunctionParam => {
                links.declare(here(i), false)?;
                parameters.insert((decl.block, name), i);
                excluded.insert(i + 2);
                if word(i + 3) == "(" {
                    excluded.insert(i + 4); // category in type(word), not a constant
                }
            }
            Interface => {
                excluded.insert(i - 1);
                links.declare(here(i), false)?;
                interfaces.insert(name, i);
            }
            Const | Param => {
                constants.insert(name, i);
            }
            Function | ConstFn => {
                excluded.insert(i - 1);
                let body = (i + 1..src.words.len())
                    .find(|&j| word(j) == "{")
                    .ok_or("missing function body")?;
                let end = (body + 1..src.words.len())
                    .find(|&j| word(j) == "}")
                    .ok_or("missing function end")?;
                if let Some(ret) = (body + 1..end).find(|&j| {
                    word(j) == "return"
                        && !operand_after(word(j - 1))
                        && !matches!(word(j - 1), "." | "let")
                }) {
                    excluded.insert(ret);
                }
                if decl.role == ConstFn {
                    functions.insert(name, i);
                    links.declare(here(i), true)?;
                    scopes.insert(i, Some(i));
                    scopes.insert(end, None);
                    excluded.extend(i + 1..body);
                } else {
                    hardware_functions.insert(name, i);
                    links.declare(here(i), false)?;
                    if word(i + 1) == "[" {
                        scopes.insert(i, Some(i));
                        scopes.insert(end, None);
                    }
                }
            }
            Argument | Let if function.is_some() => {
                private.insert((function, name), i);
                links.declare(here(i), true)?;
            }
            Loop | Let | Instance => {
                // A shadow in an inactive arm makes whole-module lexical
                // replacement ambiguous even if this specialization checks.
                shadows.insert(name);
                if decl.role == Loop {
                    excluded.insert(i - 1);
                }
            }
            _ => {}
        }
    }
    for name in shadows {
        constants.remove(name);
    }
    for &i in constants.values() {
        links.declare(here(i), src.decls[&i].role == Const)?;
    }
    for &i in arrays.values() {
        links.declare(here(i), false)?;
    }
    let mut scope = None;
    let mut arguments = Vec::new();
    for i in info.module + 1..src.words.len() {
        match word(i) {
            "(" => arguments.push(word(i - 1)),
            ")" => {
                arguments.pop();
            }
            _ => (),
        }
        if let Some(&change) = scopes.get(&i) {
            scope = change;
        }
        if excluded.contains(&i) {
            continue;
        }
        let (prev, name, next) = (word(i - 1), word(i), word(i + 1));
        if !(operand_after(prev) || matches!(prev, "where" | "in" | "if" | "return" | "depth")) {
            continue;
        }
        let before = word(i - 2);
        let prior = word(i.wrapping_sub(3));
        if prev == ">" && before == "-" && prior != ")" {
            continue;
        }
        // In pick[T=T], the label belongs to pick. The right T may be a
        // different function's formal, a module parameter or a local type.
        if next == "[" && word(i + 3) == "=" {
            if let Some(&callee) = hardware_functions.get(name) {
                links.bind(here(i), here(callee))?;
                for (label, value) in src.arguments(i) {
                    if let Some(&target) = parameters.get(&(Some(callee), word(label))) {
                        links.bind(here(label), here(target))?;
                        excluded.insert(label);
                        type_args.insert(value);
                    }
                }
            }
            continue;
        }
        // A record constructor's field label may have the same spelling
        // as a type parameter. Only the value after '=' is an operand.
        if matches!(prev, "(" | ",") && next == "=" || name == "sint" && next == "[" {
            continue;
        }
        // A map/reduce callback is a function reference even for a
        // singleton array, for which no calls survive in the hardware.
        let callback = prev == ","
            && next == ")"
            && arguments.last().is_some_and(|&callee| {
                matches!(callee, "array_map" | "array_reduce")
                    && !hardware_functions.contains_key(callee)
            });
        let owner = if (next == "(" || callback) && hardware_functions.contains_key(name) {
            hardware_functions.get(name)
        } else if next == "(" && functions.contains_key(name) {
            if matches!(name, "period" | "hz") && prev == "=" && prior == "clock" {
                continue;
            }
            if name == "frequency"
                && prev == "=="
                && i >= 6
                && word(i - 6) == "require"
                && word(i - 5) == "hz"
            {
                continue;
            }
            functions.get(name)
        } else if scope.is_some_and(|id| src.decls[&id].role == ConstFn) {
            if next == "(" {
                continue;
            }
            private.get(&(scope, name))
        } else if prev == ":" && matches!(prior, "source" | "sink") {
            interfaces.get(name)
        } else if let Some(parameter) = parameters.get(&(scope, name)) {
            Some(parameter)
        } else if types.contains_key(name)
            && (type_args.contains(&i)
                || matches!(next, "(" | ".")
                || prev == ":"
                || prev == ">" && before == "-"
                || matches!(
                    before,
                    "$packed_width"
                        | "unpack"
                        | "array_map"
                        | "array_collect"
                        | "array_of"
                        | "array_slice"
                        | "array_permute"
                ) && prev == "(")
        {
            types.get(name)
        } else if arrays.contains_key(name)
            && (next == "[" || matches!(before, "pack" | "in_bounds"))
        {
            arrays.get(name)
        } else if !matches!(next, "(" | "." | "=") {
            constants.get(name)
        } else {
            None
        };
        if let Some(&target) = owner {
            links.bind(here(i), here(target))?;
        }
    }
    Ok(())
}
