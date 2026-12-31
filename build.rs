//! Only the optional JIT needs the host LLVM distribution. Keep the default
//! interpreter build independent of llvm-config, headers and shared libraries.
use std::env;
use std::path::Path;
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    if env::var_os("CARGO_FEATURE_LLVM_ORC").is_none() {
        return;
    }

    println!("cargo:rerun-if-env-changed=LLVM_CONFIG");
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("linux")
        || env::var("CARGO_CFG_TARGET_ARCH").as_deref() != Ok("x86_64")
        || env::var("CARGO_CFG_TARGET_POINTER_WIDTH").as_deref() != Ok("64")
    {
        panic!("llvm-orc requires a 64-bit Linux x86-64 target");
    }
    let static_crt = env::var("CARGO_CFG_TARGET_FEATURE")
        .unwrap_or_default()
        .split(',')
        .any(|feature| feature == "crt-static");

    let config = env::var_os("LLVM_CONFIG").unwrap_or_else(|| "llvm-config".into());
    let query = |arg: &str| {
        let result = Command::new(&config)
            .args(arg.split_ascii_whitespace())
            .output()
            .unwrap_or_else(|e| panic!("{config:?} {arg}: {e}. Set LLVM_CONFIG to llvm-config-21"));
        if !result.status.success() {
            panic!(
                "{config:?} {arg}: {}",
                String::from_utf8_lossy(&result.stderr)
            );
        }
        String::from_utf8(result.stdout)
            .expect("llvm-config output")
            .trim()
            .to_owned()
    };

    let version = query("--version");
    if !version.starts_with("21.") {
        panic!("llvm-orc requires LLVM 21, found {version}. Set LLVM_CONFIG to llvm-config-21");
    }
    let dir = query("--libdir");
    println!("cargo:rustc-link-search=native={dir}");
    if static_crt {
        // Use LLVM's dependency order, not every installed target. Keep archives
        // out of the rlib so only referenced objects enter each final link.
        let libs = query("--link-static --libs --system-libs orcjit x86codegen irreader passes");
        for flag in libs.split_whitespace() {
            let name = flag.strip_prefix("-l").unwrap_or_else(|| {
                panic!("expected a static linker library from llvm-config, got {flag:?}")
            });
            println!("cargo:rustc-link-lib=static:-bundle={name}");
        }
        println!("cargo:rustc-link-lib=static:-bundle=stdc++");
    } else {
        link_shared(&dir, &query("--link-shared --libnames"));
    }
    println!("cargo:rustc-env=XUMI_LLVM_VERSION={version}");
}

fn link_shared(dir: &str, name: &str) {
    if !name.starts_with("libLLVM")
        || !name.contains(".so")
        || name.contains(['/', ' ', '\n'])
        || !Path::new(dir).join(name).is_file()
    {
        panic!("expected one shared LLVM library in {dir}, got {name:?}");
    }
    println!("cargo:rustc-link-lib=dylib:+verbatim={name}");
}
