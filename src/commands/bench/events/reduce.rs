//! Cut ranges of the *declared* schedule, not saved pin values. Remaining
//! clocks advance together from tick zero; feedback is always evaluated again.
use super::{Outcome, Run};
use serde_json::{json, Value};
use std::ops::Range;

const LIMIT: usize = 128;
const WORK: usize = 4_000_000;

impl Run<'_> {
    pub(super) fn reduce(&self, original: &Outcome) -> Result<Value, String> {
        let last = original.first.as_ref().expect("failed outcome")["source_step"]
            .as_u64()
            .expect("source step") as usize;
        let mut cuts: Vec<Range<usize>> = Vec::new();
        // Shortening by a whole clock period often preserves the edges of
        // a retained transfer even when deleting a single tick would not.
        let mut spans: Vec<_> = self
            .plan
            .clocks
            .iter()
            .map(|(_, clock)| clock.period)
            .collect();
        let mut size = last.saturating_sub(2);
        while size > 0 {
            spans.push(size);
            size /= 2;
        }
        spans.sort_unstable_by(|a, b| b.cmp(a));
        spans.dedup();
        let work = self.plan.phases.iter().map(|p| p.ticks).sum::<usize>();
        let mut attempts = 0;
        let mut remaining = WORK;
        let mut best = original.step;
        let mut exhausted = false;
        'sizes: for span in spans {
            let mut start = self.plan.phases[0].ticks + 1;
            while span <= last.saturating_sub(start) {
                let range = start..start + span;
                start = range.end;
                if cuts
                    .iter()
                    .any(|c| c.start < range.end && range.start < c.end)
                {
                    continue;
                }
                if attempts >= LIMIT || work > remaining {
                    exhausted = true;
                    break 'sizes;
                }
                attempts += 1;
                remaining -= work;
                cuts.push(range);
                if let Ok(test) = self.run(&cuts, false) {
                    if test.status == "failed" && test.first == original.first && test.step < best {
                        best = test.step;
                        continue;
                    }
                }
                cuts.pop();
            }
        }
        let mut report = if cuts.is_empty() {
            let mut report = json!({"status":original.status,"steps":original.step,"checks":original.checks,
                "first":original.first});
            report["first"]["step"] = json!(original.step);
            report["first"]["tick"] = json!(original.step - 1);
            report
        } else {
            let reduced = self.run(&cuts, true)?;
            if reduced.first != original.first || reduced.step != best {
                return Err("E_BENCH: unstable reduction".into());
            }
            reduced.report(&self.plan)
        };
        report["cuts"] = json!(cuts.iter().map(|c| [c.start, c.end]).collect::<Vec<_>>());
        report["attempts"] = json!(attempts);
        report["budget_exhausted"] = json!(exhausted);
        Ok(report)
    }
}
