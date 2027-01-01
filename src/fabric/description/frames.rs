//! Expand source spans only at the named-device boundary. Every resulting
//! frame has its own condition, length, checksum state and cache identity.
use super::encode::{Crc, Frame, Header, Order, Recipe};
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
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Repeat {
    count: usize,
    stride_bits: Option<usize>,
}

impl<'de> Deserialize<'de> for Declaration {
    fn deserialize<D: Deserializer<'de>>(source: D) -> Result<Self, D::Error> {
        // Avoid flatten: both the repeat spec and the original Frame must
        // still reject unknown fields, including misspelled optional ones.
        let mut table = toml::Table::deserialize(source)?;
        let repeat = table
            .remove("repeat")
            .map(toml::Value::try_into)
            .transpose()
            .map_err(D::Error::custom)?;
        let frame = toml::Value::Table(table)
            .try_into()
            .map_err(D::Error::custom)?;
        Ok(Self { frame, repeat })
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
            let Declaration { frame, repeat } = item.into_inner();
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

impl Repeat {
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

        // Charge the normalized descriptors and copied literals before
        // allocating them. The encoder separately charges actual scans.
        let fixed = frame.prefix.len() + frame.data.len() + frame.suffix.len();
        if fixed > 256 {
            return Err("more than 256 fixed bytes in a frame".into());
        }
        *budget = (self.count - 1)
            .checked_mul(256 + fixed)
            .and_then(|cost| budget.checked_sub(cost))
            .ok_or("frame expansion budget exceeded")?;
        for i in 0..self.count {
            frames.push(Frame {
                source: Some((start + i * stride, bytes)),
                ..frame.clone()
            });
        }
        Ok(())
    }
}
