// Keep the same two-stage datapath in compiler builds without repeat or smul.
pub const STAGE: &str = if cfg!(feature = "word-ops") {
    "examples/mac/Mac1.xdl"
} else {
    "tests/fixtures/Mac1.xdl"
};

pub const PRODUCT: &str = if cfg!(feature = "full-product") {
    "examples/mac/Mul8.xdl"
} else {
    "experiments/stage30a/Mul8.xdl"
};
