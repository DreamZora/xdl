use std::fs;
use std::path::Path;

// The unbound multiplier is orthogonal to extension selection and source mapping.
// Keep the real package immutable and lock the test copy only after substitution.
pub fn copy_package(sample: &Path, dir: &Path) {
    fs::create_dir(dir).unwrap();
    for item in fs::read_dir(sample.join("local")).unwrap() {
        let item = item.unwrap();
        fs::copy(item.path(), dir.join(item.file_name())).unwrap();
    }
    #[cfg(not(feature = "full-product"))]
    fs::write(dir.join("Multiply.xdl"), include_str!("Multiply.xdl")).unwrap();
}
