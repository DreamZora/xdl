use num_bigint::BigUint;
use xumi::sim::memory::{Bits, Memory, MemoryError, Read, Write};

#[test]
fn masked_old_new_hold_and_reset() {
    for (policy, first) in [(Read::Old, 0xa5), (Read::New, 0xac)] {
        let mut bank = Memory::ram(8, 1, policy, Some(&[0xa5u64])).unwrap();
        let write = Some(Write {
            address: 0,
            data: 0x3c,
            mask: 0xf,
        });
        assert_eq!(bank.output(0).known, 0);
        bank.edge(false, 0, true, write).unwrap();
        assert_eq!(
            bank.output(0),
            Bits {
                value: first,
                known: 255
            }
        );
        bank.edge(false, 1, false, None).unwrap();
        assert_eq!(bank.output(1).value, first);
        bank.edge(
            true,
            0,
            true,
            Some(Write {
                address: 0,
                data: 0,
                mask: 255,
            }),
        )
        .unwrap();
        assert_eq!(
            bank.output(0),
            Bits {
                value: 0,
                known: 255
            }
        );
        bank.edge(false, 0, true, None).unwrap();
        assert_eq!(bank.output(0).value, 0xac);
        bank.edge(false, 1, true, None).unwrap();
        assert_eq!(
            bank.output(1),
            Bits {
                value: 0,
                known: 255
            }
        );
    }
}

#[test]
fn invalid_write_neither_samples_nor_updates() {
    let mut bank = Memory::<u64>::ram(7, 2, Read::New, None).unwrap();
    bank.edge(true, 0, true, None).unwrap();
    for (data, mask) in [(128, 127), (42, 128)] {
        assert_eq!(
            bank.edge(
                false,
                0,
                true,
                Some(Write {
                    address: 0,
                    data,
                    mask
                })
            ),
            Err(MemoryError::WriteWidth)
        );
        assert_eq!(
            bank.output(0),
            Bits {
                value: 0,
                known: 127
            }
        );
    }
    bank.edge(false, 0, true, None).unwrap();
    assert_eq!(bank.output(0), Bits { value: 0, known: 0 });
}

#[test]
fn image_and_instance_isolation() {
    let mut image = [u128::MAX, 42];
    let mut a = Memory::ram(128, 2, Read::Now, Some(&image)).unwrap();
    let mut b = Memory::rom(128, 2, Read::Now, &image).unwrap();
    image[0] = 0;
    assert_eq!(a.output(0).value, u128::MAX);
    let write = Some(Write {
        address: 0,
        data: image[0],
        mask: 1 << 127,
    });
    assert_eq!(
        a.edge(false, 0, false, write),
        Err(MemoryError::CombinationalEnable)
    );
    a.edge(false, 0, true, write).unwrap();
    assert_eq!(b.edge(false, 0, true, write), Err(MemoryError::ReadOnly));
    assert_eq!(a.output(0).value, u128::MAX >> 1);
    assert_eq!(b.output(0).value, u128::MAX);
    let c = Memory::rom(128, 2, Read::Now, &image).unwrap();
    assert_ne!(b.output(0), c.output(0));
}

#[test]
fn wide_partial_knowledge_is_preserved() {
    let mut bank = Memory::<BigUint>::ram(257, 3, Read::New, None).unwrap();
    let high = BigUint::from(1u32) << 256usize;
    let low = BigUint::from(255u32);
    for (data, mask) in [(&high, &high), (&high, &low)] {
        bank.edge(
            false,
            2,
            true,
            Some(Write {
                address: 2,
                data: data.clone(),
                mask: mask.clone(),
            }),
        )
        .unwrap();
    }
    assert_eq!(
        bank.output(0),
        Bits {
            value: high.clone(),
            known: &high | &low
        }
    );
    bank.edge(false, 3, true, None).unwrap();
    assert_eq!(bank.output(0).known, (&high << 1usize) - 1u32);
}

#[test]
fn invalid_shapes_rejected_before_allocating() {
    for (w, d, e) in [
        (0, 1, MemoryError::Width),
        (65, 1, MemoryError::Width),
        (1, 0, MemoryError::Depth),
        (64, usize::MAX, MemoryError::Capacity),
    ] {
        assert_eq!(Memory::<u64>::ram(w, d, Read::Old, None).unwrap_err(), e);
    }
    assert_eq!(
        Memory::rom(8, 1, Read::Now, &[0u64, 0]).unwrap_err(),
        MemoryError::ImageLength
    );
    assert_eq!(
        Memory::rom(8, 2, Read::Now, &[0u64, 256]).unwrap_err(),
        MemoryError::ImageWord(1)
    );
}
