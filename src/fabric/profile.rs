//! Compare physical alternatives for a single design. The solver proposes;
//! neither the search order nor the amount of work is a selection criterion.
use num_bigint::BigInt;
use num_rational::BigRational;
use num_traits::{One, Signed, Zero};
use serde::{Deserialize, Deserializer, Serialize, Serializer};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::str::FromStr;

pub const REVISION: &str = "xumi-profile-v1";

#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash)]
pub enum Profile {
    Area1,
    Area2,
    Area3,
    Balanced1,
    Balanced2,
    Balanced3,
    Timing1,
    Timing2,
    Timing3,
}

impl Profile {
    pub const ALL: [Self; 9] = [
        Self::Area1,
        Self::Area2,
        Self::Area3,
        Self::Balanced1,
        Self::Balanced2,
        Self::Balanced3,
        Self::Timing1,
        Self::Timing2,
        Self::Timing3,
    ];

    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Area1 => "area-1",
            Self::Area2 => "area-2",
            Self::Area3 => "area-3",
            Self::Balanced1 => "balanced-1",
            Self::Balanced2 => "balanced-2",
            Self::Balanced3 => "balanced-3",
            Self::Timing1 => "timing-1",
            Self::Timing2 => "timing-2",
            Self::Timing3 => "timing-3",
        }
    }

    /// Components to minimize lexicographically. A design with no applicable
    /// timing endpoints has a single criterion, even under a timing profile.
    pub(super) fn score(self, a: &BigRational, timing: Option<&BigRational>) -> Vec<BigRational> {
        let Some(t) = timing else {
            return vec![a.clone()];
        };
        match self {
            Self::Area1 => vec![a * BigInt::from(2) + t],
            Self::Area2 => vec![a * BigInt::from(4) + t],
            Self::Area3 => vec![a.clone(), t.clone()],
            Self::Balanced1 => vec![a + t],
            Self::Balanced2 => vec![a * a + t * t],
            Self::Balanced3 => vec![a.max(t).clone(), a + t],
            Self::Timing1 => vec![t * BigInt::from(2) + a],
            Self::Timing2 => vec![t * BigInt::from(4) + a],
            Self::Timing3 => vec![t.clone(), a.clone()],
        }
    }
}

impl fmt::Display for Profile {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

impl FromStr for Profile {
    type Err = String;

    fn from_str(s: &str) -> Result<Self, String> {
        Self::ALL
            .into_iter()
            .find(|p| p.as_str() == s)
            .ok_or_else(|| format!("invalid optimization profile {s:?}; expected area-1..3, balanced-1..3 or timing-1..3"))
    }
}

impl Serialize for Profile {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(self.as_str())
    }
}

impl<'de> Deserialize<'de> for Profile {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        String::deserialize(deserializer)?
            .parse()
            .map_err(serde::de::Error::custom)
    }
}

/// Pool capacities exclude fixed and reserved resources. Endpoint keys include
/// the check, domain, edge and corner. With multiple physical mappings, the
/// reference table is the union of checks under the same constraint model.
/// An empty timing set is a positive assertion of inapplicability, not a gap.
#[derive(Clone, Debug, Default)]
pub struct Targets {
    pub available: BTreeMap<String, u64>,
    pub reference_ps: BTreeMap<String, BigRational>,
}

/// Measurements from the actual physical choice and independent checks.
/// Count the union of physical shares in each pool. Report a zero explicitly.
/// Use the worst slack for each required endpoint, not an average across paths.
#[derive(Clone, Debug, Default)]
pub struct Candidate {
    /// Canonical physical identity, independent of enumeration order.
    pub key: String,
    pub occupied: BTreeMap<String, u64>,
    pub slack_ps: BTreeMap<String, BigRational>,
    /// Peak local channel utilization.
    pub peak: BigRational,
    /// Prior hard failures, e.g. unrouted branches or incomplete arc coverage.
    pub rejected: Vec<String>,
}

/// Indices refer to the supplied slice. The durable report uses physical keys.
/// A timing witness is for diagnosis only and can never authorize delivery.
#[derive(Debug)]
pub struct Selection {
    pub winner: Option<usize>,
    pub runner_up: Option<usize>,
    pub witness: Option<usize>,
    pub report: Value,
}

fn check_keys<T, U>(
    kind: &str,
    expected: &BTreeMap<String, T>,
    measured: &BTreeMap<String, U>,
    rejected: &mut Vec<String>,
) -> bool {
    let before = rejected.len();
    for name in expected.keys() {
        if !measured.contains_key(name) {
            rejected.push(format!("missing {kind} {name}"));
        }
    }
    for name in measured.keys() {
        if !expected.contains_key(name) {
            rejected.push(format!("unexpected {kind} {name}"));
        }
    }
    rejected.len() == before
}

#[derive(Default)]
struct Metric<'a> {
    value: Option<BigRational>,
    limiting: Option<&'a str>,
}

// Zero-use pools contribute to the mean, even when omitted from a local
// switch claim. The final selection checks every key before using this.
pub(super) fn pressure<'a>(
    occupancy: impl Iterator<Item = (&'a str, u64, u64)>,
    count: usize,
) -> (BigRational, Option<&'a str>) {
    let mut sum = BigRational::zero();
    let mut max = BigRational::zero();
    let mut limiting = None;
    for (name, used, capacity) in occupancy {
        let u = BigRational::new(used.into(), capacity.into());
        sum += &u;
        if u > max {
            max = u;
            limiting = Some(name);
        }
    }
    let value = if count == 0 {
        BigRational::zero()
    } else {
        (max + sum / BigInt::from(count)) / BigInt::from(2)
    };
    (value, limiting)
}

fn area<'a>(targets: &'a Targets, c: &Candidate, rejected: &mut Vec<String>) -> Metric<'a> {
    if !check_keys("pool", &targets.available, &c.occupied, rejected) {
        return Metric::default();
    }
    let mut count = 0;
    for (name, &capacity) in &targets.available {
        let used = c.occupied[name];
        if used > capacity {
            rejected.push(format!(
                "pool {name}: occupied {used}, available {capacity}"
            ));
            return Metric::default();
        }
        count += usize::from(capacity != 0);
    }
    let claims = targets
        .available
        .iter()
        .filter(|(_, capacity)| **capacity != 0)
        .map(|(name, &capacity)| (name.as_str(), c.occupied[name], capacity));
    let (value, limiting) = pressure(claims, count);
    Metric {
        value: Some(value),
        limiting,
    }
}

fn timing<'a>(
    required: &'a BTreeMap<String, BigRational>,
    c: &Candidate,
    rejected: &mut Vec<String>,
) -> Metric<'a> {
    if !check_keys("endpoint", required, &c.slack_ps, rejected) {
        return Metric::default();
    }
    let mut metric = Metric::default();
    for (name, reference) in required {
        let t = (BigRational::one() - &c.slack_ps[name] / reference).max(BigRational::zero());
        if metric.value.as_ref().is_none_or(|max| t > *max) {
            metric.value = Some(t);
            metric.limiting = Some(name);
        }
    }
    metric
}

// Declaration order is the complete tie-break contract. No floating-point
// conversion, elapsed time or solver-local index participates in the ordering.
#[derive(Eq, PartialEq, Ord, PartialOrd)]
struct Rank<'a> {
    score: Vec<BigRational>,
    max: BigRational,
    sum: BigRational,
    peak: &'a BigRational,
    key: &'a str,
}

impl Rank<'_> {
    fn decided_by(&self, other: &Self) -> &'static str {
        if self.score != other.score {
            "score"
        } else if self.max != other.max {
            "max"
        } else if self.sum != other.sum {
            "sum"
        } else if self.peak != other.peak {
            "peak"
        } else {
            "key"
        }
    }
}

struct Review<'a> {
    index: usize,
    candidate: &'a Candidate,
    area: Metric<'a>,
    timing: Metric<'a>,
    rank: Option<Rank<'a>>,
    violation: Option<BigRational>,
    rejected: Vec<String>,
}

fn review<'a>(
    profile: Profile,
    targets: &'a Targets,
    required: &'a BTreeMap<String, BigRational>,
    index: usize,
    candidate: &'a Candidate,
) -> Review<'a> {
    let mut rejected = candidate.rejected.clone();
    if candidate.peak.is_negative() || candidate.peak > BigRational::one() {
        rejected.push(format!(
            "peak channel utilization {} outside 0..=1",
            candidate.peak
        ));
    }
    let area = area(targets, candidate, &mut rejected);
    if required.is_empty() && !targets.reference_ps.is_empty() {
        rejected.push("missing timing checks for this physical mapping".into());
    }
    let timing = timing(required, candidate, &mut rejected);
    // Only an otherwise legal, fully measured alternative can be the least
    // violating witness. A missing check must never improve its position.
    let violation = timing
        .value
        .as_ref()
        .filter(|t| rejected.is_empty() && **t > BigRational::one())
        .map(|t| t - BigRational::one());
    for (name, ps) in &candidate.slack_ps {
        if ps.is_negative() {
            rejected.push(format!("endpoint {name}: negative slack {ps} ps"));
        }
    }
    let rank = area
        .value
        .as_ref()
        .filter(|_| rejected.is_empty())
        .map(|a| {
            let t = timing.value.as_ref();
            Rank {
                score: profile.score(a, t),
                max: t.map_or(a, |v| a.max(v)).clone(),
                sum: t.map_or_else(|| a.clone(), |v| a + v),
                peak: &candidate.peak,
                key: &candidate.key,
            }
        });
    Review {
        index,
        candidate,
        area,
        timing,
        rank,
        violation,
        rejected,
    }
}

fn fractions(values: &BTreeMap<String, BigRational>) -> BTreeMap<&str, String> {
    values
        .iter()
        .map(|(k, v)| (k.as_str(), v.to_string()))
        .collect()
}

impl Review<'_> {
    fn report(&self, dominated_by: Option<&str>) -> Value {
        let c = self.candidate;
        let score = self.rank.as_ref().map(|rank| {
            rank.score
                .iter()
                .map(ToString::to_string)
                .collect::<Vec<_>>()
        });
        let tns = self.timing.value.as_ref().map(|_| {
            c.slack_ps
                .values()
                .filter(|v| v.is_negative())
                .sum::<BigRational>()
                .to_string()
        });
        json!({
            "key": c.key, "occupied": c.occupied, "peak": c.peak.to_string(),
            "area": self.area.value.as_ref().map(ToString::to_string),
            "limiting_pool": self.area.limiting,
            "slack_ps": fractions(&c.slack_ps),
            "worst_slack_ps": c.slack_ps.values().min().map(ToString::to_string),
            "total_negative_slack_ps": tns,
            "timing": self.timing.value.as_ref().map(ToString::to_string),
            "limiting_endpoint": self.timing.limiting,
            "score": score, "dominated_by": dominated_by, "rejected": self.rejected
        })
    }
}

// All alternatives use the same pools. Subtract only like-for-like endpoints:
// a physical register absent from the other mapping has no comparison slack.
fn difference(a: &Candidate, b: &Candidate) -> Value {
    let mut occupied = BTreeMap::new();
    for (name, &used) in &a.occupied {
        let delta = i128::from(used) - i128::from(b.occupied[name]);
        if delta != 0 {
            occupied.insert(name, delta);
        }
    }
    let mut slack = BTreeMap::new();
    for (name, ps) in &a.slack_ps {
        let Some(other) = b.slack_ps.get(name) else {
            continue;
        };
        let delta = ps - other;
        if !delta.is_zero() {
            slack.insert(name, delta.to_string());
        }
    }
    json!({ "occupied": occupied, "slack_ps": slack })
}

/// Select from a common candidate set. Invalid task definitions are errors.
/// A well-defined task with no eligible result returns diagnostics and no winner.
pub fn select(
    profile: Profile,
    targets: &Targets,
    candidates: &[Candidate],
) -> Result<Selection, String> {
    rank(profile, targets, candidates, None)
}

/// The routed timing analyzer derives obligations from each physical circuit,
/// not from the set of successful measurements. Its independent coverage gaps
/// must accompany the slacks in Candidate::rejected.
pub(super) fn select_mapped(
    profile: Profile,
    targets: &Targets,
    candidates: &[Candidate],
    required: &[BTreeMap<String, BigRational>],
) -> Result<Selection, String> {
    if required.len() != candidates.len() {
        return Err(format!(
            "expected timing requirements for {} candidates, got {}",
            candidates.len(),
            required.len()
        ));
    }
    let mut covered = BTreeSet::new();
    for checks in required {
        for (endpoint, scale) in checks {
            let expected = targets
                .reference_ps
                .get(endpoint)
                .ok_or_else(|| format!("unregistered timing endpoint {endpoint}"))?;
            if scale != expected {
                return Err(format!(
                    "inconsistent timing budget at {endpoint}: expected {expected} ps, got {scale} ps"
                ));
            }
            covered.insert(endpoint.as_str());
        }
    }
    if let Some(name) = targets
        .reference_ps
        .keys()
        .find(|name| !covered.contains(name.as_str()))
    {
        return Err(format!("no mapping requires timing endpoint {name}"));
    }
    // If every subset is the full set, use exactly the common-set report.
    let distinct = required.iter().any(|checks| checks.len() != covered.len());
    rank(profile, targets, candidates, distinct.then_some(required))
}

fn rank(
    profile: Profile,
    targets: &Targets,
    candidates: &[Candidate],
    mapped: Option<&[BTreeMap<String, BigRational>]>,
) -> Result<Selection, String> {
    if targets.available.keys().any(|k| k.trim().is_empty()) {
        return Err("empty resource pool name".into());
    }
    for (name, ps) in &targets.reference_ps {
        if name.trim().is_empty() || !ps.is_positive() {
            return Err(format!(
                "expected a named endpoint and a positive reference: {name:?} = {ps} ps"
            ));
        }
    }
    if targets.reference_ps.is_empty() && targets.available.values().all(|&n| n == 0) {
        return Err("no available resource pool or applicable timing target".into());
    }
    let mut reviews = BTreeMap::new();
    for (i, c) in candidates.iter().enumerate() {
        let checks = mapped.map_or(&targets.reference_ps, |all| &all[i]);
        if c.key.trim().is_empty()
            || reviews
                .insert(c.key.as_str(), review(profile, targets, checks, i, c))
                .is_some()
        {
            return Err(format!(
                "empty or duplicate physical choice key {:?}",
                c.key
            ));
        }
    }

    // Sweep by increasing area, breaking area ties by timing. A strictly
    // better earlier point dominates; equal points keep their physical ties.
    let mut frontier: Vec<_> = reviews
        .values()
        .filter_map(|r| r.rank.as_ref().map(|rank| (r, rank)))
        .collect();
    frontier.sort_by_key(|&(r, _)| (&r.area.value, &r.timing.value));
    let mut best: Option<&Review> = None;
    let mut dominated = BTreeMap::new();
    frontier.retain(|&(r, _)| {
        if let Some(b) = best {
            if b.timing.value < r.timing.value
                || (b.timing.value == r.timing.value && b.area.value < r.area.value)
            {
                dominated.insert(r.index, b.candidate.key.as_str());
                return false;
            }
        }
        best = Some(r);
        true
    });
    frontier.sort_unstable_by_key(|&(_, rank)| rank);
    let winner = frontier.first().map(|&(r, _)| r);
    let runner_up = frontier.get(1).map(|&(r, _)| r);
    let decided_by = match frontier.as_slice() {
        [(_, first), (_, second), ..] => Some(first.decided_by(second)),
        [_] if !dominated.is_empty() => Some("dominance"),
        [_] => Some("only_eligible"),
        [] => None,
    };
    let witness = if winner.is_none() {
        reviews
            .values()
            .filter(|r| r.violation.is_some())
            .min_by_key(|&r| (&r.violation, &r.candidate.key))
    } else {
        None
    };
    let rows: Vec<_> = reviews
        .values()
        .map(|r| {
            let mut row = r.report(dominated.get(&r.index).copied());
            if let Some(all) = mapped {
                row["required_endpoints"] = json!(all[r.index].keys().collect::<Vec<_>>());
            }
            row
        })
        .collect();
    let report = json!({
        "revision": REVISION, "profile": profile,
        "available": targets.available, "reference_ps": fractions(&targets.reference_ps),
        "timing_applicable": !targets.reference_ps.is_empty(),
        "winner": winner.map(|r| &r.candidate.key),
        "runner_up": runner_up.map(|r| &r.candidate.key),
        "witness": witness.map(|r| &r.candidate.key),
        "decided_by": decided_by, "candidates": rows,
        "winner_minus_runner_up": winner.zip(runner_up).map(|(a, b)| difference(a.candidate, b.candidate)),
    });
    Ok(Selection {
        winner: winner.map(|r| r.index),
        runner_up: runner_up.map(|r| r.index),
        witness: witness.map(|r| r.index),
        report,
    })
}

#[cfg(test)]
mod tests;
