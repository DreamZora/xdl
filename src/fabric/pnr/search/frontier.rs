//! Monotone integer priorities. Most steps are much shorter than a 64-cost
//! window; the overflow heap preserves the full range of congestion prices.
//! Every edge has positive cost, so a bucket is complete when it wins.
use std::cmp::Reverse;
use std::collections::BinaryHeap;

const WINDOW: usize = u64::BITS as usize;

pub(super) struct Frontier {
    // Sort one distance at a time, in the same state order as a tuple heap.
    current: u64,
    ready: Vec<usize>,
    read: usize,
    // Bit i refers to the distance congruent to i in [current,current+64).
    occupied: u64,
    buckets: [Vec<usize>; WINDOW],
    distant: BinaryHeap<Reverse<(u64, usize)>>,
}

impl Default for Frontier {
    fn default() -> Self {
        Self {
            current: 0,
            ready: Vec::new(),
            read: 0,
            occupied: 0,
            buckets: std::array::from_fn(|_| Vec::new()),
            distant: BinaryHeap::new(),
        }
    }
}

impl Frontier {
    pub fn clear(&mut self) {
        self.current = 0;
        self.ready.clear();
        self.read = 0;
        while self.occupied != 0 {
            self.buckets[self.occupied.trailing_zeros() as usize].clear();
            self.occupied &= self.occupied - 1;
        }
        self.distant.clear();
    }

    #[inline]
    pub fn push(&mut self, cost: u64, state: usize) {
        debug_assert!(cost > self.current || (cost == 0 && self.ready.is_empty()));
        if cost - self.current < WINDOW as u64 {
            let slot = cost as usize % WINDOW;
            self.occupied |= 1 << slot;
            self.buckets[slot].push(state);
        } else {
            self.distant.push(Reverse((cost, state)));
        }
    }

    // The other search front may settle the path before we consume this
    // distance. Do not sort a potentially large last bucket on peek.
    #[inline]
    pub fn next_cost(&self) -> Option<u64> {
        if self.read != self.ready.len() {
            return Some(self.current);
        }
        let distant = self.distant.peek().map(|Reverse((cost, _))| *cost);
        if self.occupied == 0 {
            return distant;
        }
        let delta = self
            .occupied
            .rotate_right(self.current as u32)
            .trailing_zeros();
        let near = self.current + u64::from(delta);
        Some(distant.map_or(near, |cost| cost.min(near)))
    }

    fn open(&mut self, cost: u64) {
        self.current = cost;
        self.ready.clear();
        self.read = 0;
        let slot = cost as usize % WINDOW;
        if self.occupied & (1 << slot) != 0 {
            self.occupied &= !(1 << slot);
            std::mem::swap(&mut self.ready, &mut self.buckets[slot]);
        }
        // A formerly distant item can tie a newer short step. They must
        // compete in one sort, not in two queues with a fixed preference.
        while self
            .distant
            .peek()
            .is_some_and(|Reverse((c, _))| *c == cost)
        {
            let Reverse((_, state)) = self.distant.pop().unwrap();
            self.ready.push(state);
        }
        self.ready.sort_unstable();
    }

    #[inline]
    pub fn pop_at(&mut self, cost: u64) -> usize {
        if self.read == self.ready.len() {
            self.open(cost);
        }
        let state = self.ready[self.read];
        self.read += 1;
        state
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn old_overflow_and_new_short_steps_compete_by_state() {
        let mut queue = Frontier::default();
        let mut heap = BinaryHeap::new();
        let long = u64::from(u32::MAX);
        for (cost, state) in [
            (0, 14),
            (0, 13),
            (64, 7),
            (64, 3),
            (65, 5),
            (63, 8),
            (long, 9),
        ] {
            queue.push(cost, state);
            heap.push(Reverse((cost, state)));
        }
        while let Some(Reverse((cost, state))) = heap.pop() {
            assert_eq!(queue.next_cost(), Some(cost));
            assert_eq!(queue.pop_at(cost), state);
            let extra: &[(u64, usize)] = match state {
                8 => &[(64, 6), (64, 2), (65, 4), (126, 6)],
                9 => &[(long + 65, 20), (long + 64, 22), (long + 63, 23)],
                _ => &[],
            };
            for &(cost, state) in extra {
                queue.push(cost, state);
                heap.push(Reverse((cost, state)));
            }
        }
        assert_eq!(queue.next_cost(), None);
    }

    #[test]
    fn clear_discards_a_partial_layer_and_both_pending_ranges() {
        let mut queue = Frontier::default();
        for state in (0..1024).rev() {
            queue.push(0, state);
            queue.push(11, state);
            queue.push(125, state);
        }
        assert_eq!(queue.pop_at(0), 0);
        queue.clear();
        assert_eq!(queue.next_cost(), None);
        queue.push(0, 10);
        assert_eq!(queue.pop_at(0), 10);
        assert_eq!(queue.next_cost(), None);
    }
}
