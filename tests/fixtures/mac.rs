// Keep the same two-stage datapath in compiler builds without repeat or smul.
pub const STAGE: &str = if cfg!(feature = "word-ops") {
    "examples/mac/Mac1.xum"
} else {
    "tests/fixtures/Mac1.xum"
};

pub const PRODUCT: &str = if cfg!(feature = "full-product") {
    "examples/mac/Mul8.xum"
} else {
    "experiments/stage30a/Mul8.xum"
};
