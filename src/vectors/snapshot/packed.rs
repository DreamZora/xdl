//! Decoded snapshots store port names only once. Digit counts precede
//! values in sorted port order. Optional observations can vary by row.
//! This in-memory representation is never read from disk or user input.
use super::*;

const UNKNOWN: u32 = u32::MAX;

pub(in crate::vectors) struct Rows<R> {
    current: R,
    // The shape of an absent optional map lives here until needed again.
    spare: R,
    digits: Vec<u32>,
}

impl<R: Default> Rows<R> {
    pub(in crate::vectors) fn new(bytes: usize) -> Self {
        Self {
            current: R::default(),
            spare: R::default(),
            // Provision one u32 per six source bytes: decimal payloads pack
            // more densely, but short pins also require presence and lengths.
            digits: Vec::with_capacity(bytes / 6),
        }
    }

    pub(super) fn len(&self) -> usize {
        self.digits.len()
    }
}

fn save<T: Pin + Default>(shape: &mut Pins<T>, row: &Pins<T>, data: &mut Vec<u32>) {
    // All rows have passed complete interface validation for the same plan.
    if shape.0.is_empty() {
        shape
            .0
            .extend(row.0.keys().map(|k| (k.clone(), T::default())));
    }
    for value in row.0.values() {
        if let Some(number) = value.number() {
            if let Some(word) = number.to_u32() {
                data.push(1);
                data.push(word);
            } else {
                let digits = number.iter_u32_digits();
                data.push(digits.len() as u32);
                data.extend(digits);
            }
        } else {
            data.push(UNKNOWN);
        }
    }
}

fn save_optional<T: Pin + Default>(
    shape: &mut Option<Pins<T>>,
    row: &Option<Pins<T>>,
    data: &mut Vec<u32>,
) {
    data.push(u32::from(row.is_some()));
    if let Some(row) = row {
        save(shape.get_or_insert_default(), row, data);
    }
}

trait Stored: Pin + Default {
    fn restore(&mut self, digits: &[u32]);
}

impl Stored for BigUint {
    fn restore(&mut self, digits: &[u32]) {
        self.assign_from_slice(digits);
    }
}

impl Stored for Option<BigUint> {
    fn restore(&mut self, digits: &[u32]) {
        self.get_or_insert_default().assign_from_slice(digits);
    }
}

fn load<T: Stored>(shape: &mut Pins<T>, data: &[u32], cursor: &mut usize) {
    for value in shape.0.values_mut() {
        let length = data[*cursor];
        *cursor += 1;
        if length == UNKNOWN {
            *value = T::UNKNOWN.expect("unknown event expectation");
        } else {
            let end = *cursor + length as usize;
            value.restore(&data[*cursor..end]);
            *cursor = end;
        }
    }
}

fn load_optional<T: Stored>(
    current: &mut Option<Pins<T>>,
    spare: &mut Option<Pins<T>>,
    data: &[u32],
    cursor: &mut usize,
) {
    let present = data[*cursor] != 0;
    *cursor += 1;
    if current.is_some() != present {
        std::mem::swap(current, spare);
    }
    if let Some(value) = current {
        load(value, data, cursor);
    }
}

impl Rows<Event> {
    pub(super) fn push(&mut self, row: &Event) {
        save(&mut self.current.inputs, &row.inputs, &mut self.digits);
        save_optional(&mut self.spare.expect, &row.expect, &mut self.digits);
    }

    pub(super) fn next(&mut self, cursor: &mut usize) -> &Event {
        load(&mut self.current.inputs, &self.digits, cursor);
        load_optional(
            &mut self.current.expect,
            &mut self.spare.expect,
            &self.digits,
            cursor,
        );
        &self.current
    }
}

#[cfg(feature = "llvm-orc")]
impl Rows<Row> {
    pub(in crate::vectors) fn push(&mut self, row: &Row) {
        save(&mut self.current.inputs, &row.inputs, &mut self.digits);
        save_optional(&mut self.spare.before, &row.before, &mut self.digits);
        save_optional(&mut self.spare.expect, &row.expect, &mut self.digits);
    }

    pub(in crate::vectors) fn next(&mut self, cursor: &mut usize) -> &Row {
        load(&mut self.current.inputs, &self.digits, cursor);
        load_optional(
            &mut self.current.before,
            &mut self.spare.before,
            &self.digits,
            cursor,
        );
        load_optional(
            &mut self.current.expect,
            &mut self.spare.expect,
            &self.digits,
            cursor,
        );
        &self.current
    }
}
