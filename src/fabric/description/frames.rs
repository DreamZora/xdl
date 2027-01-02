//! Expand spans only at the named-device boundary. A packet span repeats
//! framing and checksums; a record span stays inside one addressed bank.
use super::encode::{Bank, Crc, Frame, Header, Order, Recipe};
use serde::{de::Error, Deserialize, Deserializer};
use toml::Spanned;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Spec {
    order: Order,
    crc: Crc,
    block_length: Option<u8>,
    #[serde(default)]
    header: Vec<Header>,
    frames: Vec<Spanned<Declaration>>,
}

struct Declaration {
    frame: Frame,
    repeat: Option<Repeat>,
    records: Vec<(usize, RecordSpan)>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Repeat {
    count: usize,
    stride_bits: Option<usize>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RecordSpan {
    count: usize,
    stride_bits: Option<usize>,
    address_step: Option<u32>,
}

fn take_repeat<T: serde::de::DeserializeOwned>(
    table: &mut toml::Table,
) -> Result<Option<T>, toml::de::Error> {
    table
        .remove("repeat")
        .map(toml::Value::try_into)
        .transpose()
}

impl<'de> Deserialize<'de> for Declaration {
    fn deserialize<D: Deserializer<'de>>(source: D) -> Result<Self, D::Error> {
        // Avoid flatten: both the repeat spec and the original Frame must
        // still reject unknown fields, including misspelled optional ones.
        let mut table = toml::Table::deserialize(source)?;
        let repeat = take_repeat(&mut table).map_err(D::Error::custom)?;
        let mut records = Vec::new();
        if let Some(entries) = table
            .get_mut("bank")
            .and_then(|bank| bank.get_mut("records"))
            .and_then(toml::Value::as_array_mut)
        {
            for (i, entry) in entries.iter_mut().enumerate() {
                if let Some(record) = entry.as_table_mut() {
                    if let Some(span) = take_repeat(record)
                        .map_err(|e| D::Error::custom(format!("bank.records[{i}].repeat: {e}")))?
                    {
                        records.push((i, span));
                    }
                }
            }
        }
        let frame = toml::Value::Table(table)
            .try_into()
            .map_err(D::Error::custom)?;
        Ok(Self {
            frame,
            repeat,
            records,
        })
    }
}

impl Spec {
    pub(super) fn first_omission(&self) -> Option<usize> {
        self.frames.iter().position(|item| {
            let frame = &item.get_ref().frame;
            frame.source.is_some() && (frame.when.is_some() || frame.trim)
        })
    }

    pub(super) fn take_recipe(
        &mut self,
        bits: u32,
        line: impl Fn(usize) -> usize,
    ) -> Result<Recipe, String> {
        let mut frames = Vec::with_capacity(self.frames.len());
        let mut budget = 64 * 1024 * 1024;
        for (i, item) in std::mem::take(&mut self.frames).into_iter().enumerate() {
            let at = item.span().start;
            let Declaration {
                mut frame,
                repeat,
                records,
            } = item.into_inner();
            if let Some(bank) = &mut frame.bank {
                if !records.is_empty() {
                    expand_records(bank, records, bits as usize, &mut budget).map_err(|why| {
                        format!("line {}: recipe.frames[{i}].bank.{why}", line(at))
                    })?;
                }
            }
            if let Some(span) = repeat {
                span.expand(frame, bits as usize, &mut frames, &mut budget)
                    .map_err(|why| {
                        format!("line {}: recipe.frames[{i}].repeat: {why}", line(at))
                    })?;
            } else {
                frames.push(frame);
            }
        }
        Ok(Recipe {
            order: self.order,
            crc: self.crc,
            block_length: self.block_length,
            header: std::mem::take(&mut self.header),
            frames,
        })
    }
}

fn expand_records(
    bank: &mut Bank,
    spans: Vec<(usize, RecordSpan)>,
    bits: usize,
    budget: &mut usize,
) -> Result<(), String> {
    let width = bank.data_bits().map_err(|e| format!("records: {e}"))?;
    let mut capacity = bank.records.len();
    // Prove the last address and bound the *whole* allocation before
    // expanding any column. Later encoding checks collisions across spans.
    for (index, span) in &spans {
        let first = &bank.records[*index];
        let step = span.address_step.unwrap_or(1);
        let path = || format!("records[{index}].repeat");
        if step == 0 {
            return Err(format!("{}: address_step must be positive", path()));
        }
        let repeat = Repeat {
            count: span.count,
            stride_bits: span.stride_bits,
        };
        repeat
            .check(first.source, width, bits)
            .and_then(|_| repeat.charge(std::mem::size_of_val(first), budget))
            .map_err(|e| format!("{}: {e}", path()))?;
        if span.count - 1 > ((u32::MAX - first.address) / step) as usize {
            return Err(format!("{}: frame address overflow", path()));
        }
        capacity += span.count - 1;
    }
    let mut spans = spans.into_iter().peekable();
    let mut expanded = Vec::with_capacity(capacity);
    for (i, first) in std::mem::take(&mut bank.records).into_iter().enumerate() {
        if let Some((_, span)) = spans.next_if(|(index, _)| *index == i) {
            for j in 0..span.count {
                let mut record = first.clone();
                record.address += j as u32 * span.address_step.unwrap_or(1);
                record.source += j * span.stride_bits.unwrap_or(width);
                expanded.push(record);
            }
        } else {
            expanded.push(first);
        }
    }
    bank.records = expanded;
    Ok(())
}

impl Repeat {
    fn check(&self, start: usize, width: usize, bits: usize) -> Result<usize, String> {
        let stride = self.stride_bits.unwrap_or(width);
        if self.count == 0 || width == 0 || stride == 0 {
            return Err("count, source bytes and stride_bits must be positive".into());
        }
        let end = (self.count - 1)
            .checked_mul(stride)
            .and_then(|offset| start.checked_add(offset))
            .and_then(|last| last.checked_add(width))
            .ok_or("source address overflow")?;
        if end > bits {
            return Err(format!(
                "source end {end} exceeds {bits} configuration bits"
            ));
        }

        Ok(stride)
    }

    fn charge(&self, entry_bytes: usize, budget: &mut usize) -> Result<(), String> {
        *budget = (self.count - 1)
            .checked_mul(entry_bytes)
            .and_then(|cost| budget.checked_sub(cost))
            .ok_or("frame expansion budget exceeded")?;
        Ok(())
    }

    fn expand(
        self,
        frame: Frame,
        bits: usize,
        frames: &mut Vec<Frame>,
        budget: &mut usize,
    ) -> Result<(), String> {
        let (start, bytes) = frame.source.ok_or("expected a source range")?;
        if frame.bank.is_some() {
            return Err("bank cannot be repeated".into());
        }
        let width = bytes.checked_mul(8).ok_or("source bit count overflow")?;
        let stride = self.check(start, width, bits)?;
        let fixed = frame.prefix.len() + frame.data.len() + frame.suffix.len();
        if fixed > 256 {
            return Err("more than 256 fixed bytes in a frame".into());
        }
        self.charge(256 + fixed, budget)?;
        for i in 0..self.count {
            frames.push(Frame {
                source: Some((start + i * stride, bytes)),
                ..frame.clone()
            });
        }
        Ok(())
    }
}
