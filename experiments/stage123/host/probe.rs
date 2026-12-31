mod panel;
use panel::*;

fn readout(words: &mut [u32; 5]) {
    let base = words.as_mut_ptr();
    // Both test layouts fit in five aligned words. The Xumi harness supplies their contents.
    unsafe {
        println!(
            "{} {} {} {}",
            read_gain(base),
            read_version(base),
            read_pending(base),
            take_errors(base)
        );
    }
}

fn show_window(words: &[u32; 5]) {
    for word in words {
        print!("{word} ");
    }
    println!();
}

fn main() {
    for item in [
        GAIN_OFFSET,
        VERSION_OFFSET,
        PENDING_OFFSET,
        ERRORS_OFFSET,
        GAIN_MASK,
        VERSION_MASK,
        PENDING_MASK,
        ERRORS_MASK,
        GAIN_RESET,
        PENDING_RESET,
        ERRORS_RESET,
    ] {
        print!("{item} ");
    }
    println!();
    let mut words = std::array::from_fn(|i| 0xffffff00 | (4 * i as u32));
    readout(&mut words);
    unsafe {
        write_gain(words.as_mut_ptr(), 0xffffe7a5);
        show_window(&words);
        clear_pending(words.as_mut_ptr(), 0xa5a50c33);
    }
    show_window(&words);
    for line in std::io::stdin().lines() {
        let words: Vec<u32> = line
            .unwrap()
            .split_whitespace()
            .map(|x| x.parse().unwrap())
            .collect();
        readout(&mut words.try_into().unwrap());
    }
}
