use super::*;

#[derive(Default)]
struct Options(BTreeMap<String, Vec<String>>);

impl Options {
    fn many(&mut self, key: &str) -> Vec<String> {
        self.0.remove(key).unwrap_or_default()
    }

    fn one(&mut self, key: &str) -> Option<String> {
        self.many(key).pop()
    }

    fn need(&mut self, key: &str) -> Result<String> {
        self.one(key).ok_or_else(|| format!("expected {key}"))
    }

    fn positive(&mut self, key: &str) -> Result<Option<usize>> {
        self.one(key)
            .map(|raw| {
                raw.parse()
                    .ok()
                    .filter(|&n| n > 0)
                    .ok_or_else(|| format!("{key} requires a positive number of cycles"))
            })
            .transpose()
    }

    // Consume only options that have a meaning for the selected rule and mode.
    // This also rejects a second rule or a second timeline.
    fn check(mut self) -> Result<Check> {
        let reset = self.one("--reset");
        let probes = self.many("--probe");
        let mode = if let Some(file) = self.one("--sim") {
            let orc = crate::vectors::select_engine(self.one("--engine").as_deref(), true)?;
            let icarus = if !probes.is_empty() && self.0.contains_key("--iverilog") {
                Some((self.need("--iverilog")?, self.need("--vvp")?))
            } else {
                None
            };
            Mode::Samples { file, orc, icarus }
        } else if let Some(file) = self.one("--events") {
            let domain = self.one("--domain");
            let deliver_domain = self
                .0
                .contains_key("--ordered")
                .then(|| self.one("--deliver-domain"))
                .flatten();
            Mode::Events {
                file,
                domain,
                deliver_domain,
            }
        } else if let Some(target) = self.one("--formal") {
            let depth = self.positive("--depth")?.unwrap_or(8);
            if depth < 2 {
                return Err("--depth must be at least 2".into());
            }
            Mode::Formal {
                target,
                yosys: self.need("--yosys")?,
                depth,
            }
        } else if self.0.remove("--emit-monitor").is_some() {
            Mode::Export
        } else {
            return Err("expected --sim, --events, --formal or --emit-monitor".into());
        };
        let simulation = matches!(mode, Mode::Samples { .. } | Mode::Events { .. });
        if !simulation && !probes.is_empty() {
            return Err("--probe requires simulation".into());
        }
        let mut trigger = vec![];
        let mut cancel = None;
        let rule = if let Some(pin) = self.one("--assert") {
            let equals = self
                .one("--equals")
                .map(|raw| {
                    raw.parse::<BigUint>()
                        .map_err(|_| "expected a nonnegative bit pattern")
                })
                .transpose()?
                .unwrap_or_else(BigUint::one);
            trigger = self.many("--trigger");
            cancel = self.one("--cancel");
            Rule::Assert { pin, equals }
        } else if let Some(pin) = self.one("--response") {
            trigger = self.many("--trigger");
            if trigger.is_empty() {
                return Err("--response requires --trigger".into());
            }
            Rule::Response {
                pin,
                within: self
                    .positive("--within")?
                    .ok_or("--response requires --within")?,
                enable: self.one("--enable"),
            }
        } else if self.0.contains_key("--past") {
            let mut pair = self.many("--past").into_iter();
            trigger = self.many("--trigger");
            cancel = self.one("--cancel");
            Rule::Past {
                source: pair.next().unwrap(),
                target: pair.next().unwrap(),
                cycles: self.positive("--cycles")?.unwrap_or(1),
            }
        } else if self.0.contains_key("--stable") {
            let mut fields = self.many("--stable").into_iter();
            cancel = self.one("--cancel");
            Rule::Stable {
                valid: fields.next().unwrap(),
                ready: fields.next().unwrap(),
                fields: fields.collect(),
            }
        } else if simulation && self.0.contains_key("--cover") {
            Rule::Cover(self.many("--cover"))
        } else if simulation && self.0.contains_key("--ordered") {
            let mut pair = self.many("--ordered").into_iter();
            let (accept, deliver) = (self.many("--accept"), self.many("--deliver"));
            if accept.is_empty() || deliver.is_empty() {
                return Err("--ordered requires --accept and --deliver".into());
            }
            cancel = self.one("--cancel");
            Rule::Ordered {
                input: pair.next().unwrap(),
                output: pair.next().unwrap(),
                accept,
                deliver,
                within: self.positive("--within")?,
            }
        } else if !probes.is_empty() {
            Rule::Observe
        } else {
            return Err("choose a supported property or --probe".into());
        };
        let (assumptions, pause) = if simulation && !matches!(rule, Rule::Observe) {
            (self.many("--assume"), self.one("--pause"))
        } else {
            (vec![], None)
        };
        if let Some(key) = self.0.keys().next() {
            return Err(format!("{key} does not apply to this property or mode"));
        }
        Ok(Check {
            mode,
            rule,
            trigger,
            cancel,
            assumptions,
            pause,
            probes,
            reset,
        })
    }
}

pub(super) fn parse(
    mut args: impl Iterator<Item = String>,
) -> Result<(Files, xumi::Parameters, Check)> {
    let top = args
        .next()
        .filter(|arg| !arg.starts_with('-'))
        .ok_or("expected design file")?;
    let mut args = args.peekable();
    let mut design = DesignArgs::default();
    let mut opts = Options::default();
    while let Some(key) = args.next() {
        if design.option(&key, || {
            args.next()
                .ok_or_else(|| format!("missing argument for {key}"))
        })? {
            continue;
        }
        let (min, variadic) = match key.as_str() {
            "--past" | "--ordered" => (2, false),
            "--stable" => (3, true),
            "--cover" | "--accept" | "--deliver" => (1, true),
            "--emit-monitor" => (0, false),
            "--sim" | "--events" | "--engine" | "--domain" | "--deliver-domain" | "--formal"
            | "--depth" | "--yosys" | "--iverilog" | "--vvp" | "--pause" | "--assume"
            | "--cancel" | "--reset" | "--enable" | "--capture" | "--probe" | "--cycles"
            | "--response" | "--trigger" | "--within" | "--equals" | "--assert" => (1, false),
            _ => return Err(format!("unexpected argument {key}")),
        };
        if !matches!(key.as_str(), "--trigger" | "--probe" | "--assume")
            && opts.0.contains_key(&key)
        {
            return Err(format!("duplicate {key}"));
        }
        let values = opts.0.entry(key.clone()).or_default();
        let start = values.len();
        while variadic || values.len() - start < min {
            let Some(value) = args.next_if(|s| !s.starts_with('-') || s == "-") else {
                break;
            };
            values.push(value);
        }
        if values.len() - start < min {
            return Err(format!("expected {min} argument(s) for {key}"));
        }
    }
    if !design.package_dirs.is_empty() || design.lock_file.is_some() {
        return Err("properties checks the logical design, not physical extensions".into());
    }
    let output = if opts.0.contains_key("--emit-monitor") {
        None
    } else {
        opts.one("--capture")
    };
    let files = Files {
        top,
        libs: design.libs,
        libraries: design.libraries,
        library_roots: design.library_roots,
        extensions: None,
        output,
        timing: design.timing,
        images: design.images,
    };
    Ok((files, design.params, opts.check()?))
}

impl Check {
    pub(super) fn bind<'a>(&self, build: &'a Build) -> Result<(&'a Domain, &'a Domain)> {
        let design = &build.root().design;
        let domains = &design.domains;
        let select = |name: &str| {
            domains
                .get(name)
                .ok_or_else(|| format!("unknown domain {name}"))
        };
        let (issue, receipt) = if let Mode::Events {
            domain,
            deliver_domain,
            ..
        } = &self.mode
        {
            let issue = match domain {
                Some(name) => select(name)?,
                None if domains.len() == 1 => domains.values().next().unwrap(),
                _ => return Err("--events requires --domain NAME for multiple domains".into()),
            };
            let receipt = deliver_domain
                .as_deref()
                .map(select)
                .transpose()?
                .unwrap_or(issue);
            if let Some(reset) = &self.reset {
                if issue.reset.as_ref() != Some(reset) {
                    return Err(format!("reset {reset} does not match selected domain"));
                }
            }
            (issue, receipt)
        } else {
            let reset = self.reset.as_deref().unwrap_or("rst");
            let error =
                "expected a single rising clock and the specified active-high synchronous reset";
            let domain = domains.values().next().ok_or(error)?;
            if domains.len() != 1
                || domain.edge != Edge::Rising
                || domain.reset.as_deref() != Some(reset)
                || !domain.active_high
                || domain.mode != ResetMode::Sync
            {
                return Err(error.into());
            }
            (domain, domain)
        };
        if let Some(cancel) = &self.cancel {
            if domains.values().any(|d| d.reset.as_ref() == Some(cancel)) {
                return Err(format!("{cancel} is already handled by its domain reset; omit --cancel or supply a separate data bit"));
            }
        }
        let width = |name: &str| {
            design
                .signals
                .iter()
                .find(|s| {
                    s.name == name
                        && matches!(s.role, Role::Input | Role::Output { .. })
                        && !matches!(s.ty, Type::Clock | Type::Reset)
                        && !domains.values().any(|d| d.reset.as_deref() == Some(name))
                })
                .map(|s| s.ty.width())
                .ok_or_else(|| format!("expected a data pin, got {name}"))
        };
        let bit = |pin: &String| {
            if width(pin)? == 1 {
                Ok(())
            } else {
                Err(format!("expected a one-bit data pin, got {pin}"))
            }
        };
        self.trigger
            .iter()
            .chain(&self.cancel)
            .chain(&self.pause)
            .chain(&self.assumptions)
            .try_for_each(bit)?;
        match &self.rule {
            Rule::Assert { pin, equals } => {
                if equals.bits() > width(pin)? as u64 {
                    return Err(format!("expected value does not fit {pin}"));
                }
            }
            Rule::Response { pin, enable, .. } => {
                bit(pin)?;
                enable.iter().try_for_each(bit)?;
            }
            Rule::Cover(pins) => pins.iter().try_for_each(bit)?,
            Rule::Stable {
                valid,
                ready,
                fields,
            } => {
                bit(valid)?;
                bit(ready)?;
                for name in fields {
                    width(name)?;
                }
            }
            Rule::Past { source, target, .. }
            | Rule::Ordered {
                input: source,
                output: target,
                ..
            } => {
                if width(source)? != width(target)? {
                    return Err(format!("pin widths differ: {source} and {target}"));
                }
                if let Rule::Ordered {
                    accept, deliver, ..
                } = &self.rule
                {
                    accept.iter().chain(deliver).try_for_each(bit)?;
                    for (clock, id, pins) in [(issue, source, accept), (receipt, target, deliver)] {
                        for pin in std::iter::once(id).chain(pins) {
                            let Some(domain) = design
                                .signals
                                .iter()
                                .find(|s| s.name == *pin)
                                .and_then(|s| s.domain.as_ref())
                            else {
                                continue;
                            };
                            if domains.get(domain).is_some_and(|d| !std::ptr::eq(d, clock)) {
                                return Err(format!("{pin} belongs to domain {domain}, not the selected transaction clock"));
                            }
                        }
                    }
                }
            }
            Rule::Observe => {}
        }
        Ok((issue, receipt))
    }
}
