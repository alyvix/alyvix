// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! Builds the C++ kernels and says how to link them.
//!
//! 1. Runs `conan install` on `native/conan/conanfile.txt` with the lock file and the profile
//!    of the target, and asks for the result as JSON.
//! 2. Reads from it, for every component of every package, the include folders, the library
//!    folders, the libraries and the system libraries.
//! 3. Compiles `native/cpp/alyvix_kernels` with the `cc` crate, with the settings of the
//!    Cargo profile.
//! 4. Prints the link lines, a component before the components it needs.
//!
//! `ALYVIX_NATIVE_DEPS_DEBUG=1` asks Conan for OpenCV and Tesseract with debug information
//! and without optimisation. The default is their release build, also under `cargo build`.
//!
//! `ALYVIX_NATIVE_OFFLINE=1` forbids Conan to use the network: every package must already be
//! in its cache.
//!
//! A build script reports a problem by stopping with a message, which Cargo shows to the
//! developer.

use std::collections::BTreeSet;
use std::env;
use std::path::{Path, PathBuf};
use std::process::Command;

use serde_json::Value;

/// The C++ sources of the kernels, in `native/cpp/alyvix_kernels`.
const KERNEL_SOURCES: [&str; 5] = [
    "contouring.cpp",
    "image.cpp",
    "ocr.cpp",
    "rectangle.cpp",
    "versions.cpp",
];

/// What one component of a Conan package gives to the build.
struct Component {
    /// `package::component`.
    name: String,
    include_dirs: Vec<String>,
    lib_dirs: Vec<String>,
    libs: Vec<String>,
    system_libs: Vec<String>,
    /// Apple frameworks.
    frameworks: Vec<String>,
    /// Names of the components this one needs.
    needs: Vec<String>,
}

fn cargo_variable(name: &str) -> String {
    env::var(name).unwrap_or_else(|_| panic!("Cargo sets {name} for a build script"))
}

fn switched_on(name: &str) -> bool {
    println!("cargo::rerun-if-env-changed={name}");
    env::var(name).as_deref() == Ok("1")
}

/// Name of the file in `native/conan/profiles` for an operating system and a processor.
fn profile_name(os: &str, arch: &str) -> &'static str {
    match (os, arch) {
        ("windows", "x86_64") => "windows-x64",
        ("linux", "x86_64") => "linux-x64",
        ("linux", "aarch64") => "linux-arm64",
        ("macos", "aarch64") => "macos-arm64",
        ("macos", "x86_64") => "macos-x64",
        _ => panic!("native/conan/profiles has no Conan profile for {os} on {arch}"),
    }
}

/// The profile of the machine that builds, from its target triple.
fn profile_of_triple(triple: &str) -> &'static str {
    let arch = triple.split('-').next().unwrap_or_default();
    let os = ["windows", "linux", "darwin"]
        .into_iter()
        .find(|os| triple.contains(os))
        .map_or("", |os| if os == "darwin" { "macos" } else { os });
    profile_name(os, arch)
}

fn strings(value: &Value) -> Vec<String> {
    value
        .as_array()
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_owned)
                .collect()
        })
        .unwrap_or_default()
}

fn conan_install(conan_dir: &Path, out_dir: &Path) -> Value {
    let target_os = cargo_variable("CARGO_CFG_TARGET_OS");
    let windows = target_os == "windows";
    let profiles = conan_dir.join("profiles");
    let host = profile_name(&target_os, &cargo_variable("CARGO_CFG_TARGET_ARCH"));
    let build = profile_of_triple(&cargo_variable("HOST"));

    let mut conan = Command::new("conan");
    conan
        .arg("install")
        .arg(conan_dir)
        .args(["--build=missing", "--format=json"])
        .arg("--lockfile")
        .arg(conan_dir.join("conan.lock"))
        .arg("--profile:host")
        .arg(profiles.join(host))
        .arg("--profile:build")
        .arg(profiles.join(build))
        .args(["-s:b", "build_type=Release"])
        // The files Conan writes for a shell must not land among the sources.
        .arg("--output-folder")
        .arg(out_dir.join("conan"));
    if switched_on("ALYVIX_NATIVE_OFFLINE") {
        conan.arg("--no-remote");
    }
    if windows {
        // The C runtime of the libraries must be the one Rust links: the static one when the
        // target feature `crt-static` is on, the DLLs otherwise.
        let features = cargo_variable("CARGO_CFG_TARGET_FEATURE");
        let runtime = if features.split(',').any(|feature| feature == "crt-static") {
            "compiler.runtime=static"
        } else {
            "compiler.runtime=dynamic"
        };
        conan.args(["-s:a", runtime]);
    }
    let deps_debug = switched_on("ALYVIX_NATIVE_DEPS_DEBUG");
    if deps_debug && windows {
        // Rust always links the release C runtime, so the libraries cannot be plain debug
        // builds. The two direct ways do not work with these recipes: with
        // `build_type=Debug` and `compiler.runtime_type=Release` Tesseract does not find the
        // Leptonica library, and OpenCV has no `RelWithDebInfo` configuration. What is left
        // is the release configuration with its compiler flags replaced: no optimisation,
        // debug information inside the object files. The flags are made part of the package
        // id, so these binaries do not replace the optimised ones in the Conan cache.
        let flags = "/DNDEBUG /Od /Ob0 /Z7";
        conan.args(["-s:h", "build_type=Release"]);
        conan.arg("-c:h").arg(format!(
            "tools.cmake.cmaketoolchain:extra_variables=\
             {{'CMAKE_C_FLAGS_RELEASE': '{flags}', 'CMAKE_CXX_FLAGS_RELEASE': '{flags}'}}"
        ));
        conan.args([
            "-c:h",
            "tools.info.package_id:confs=['tools.cmake.cmaketoolchain:extra_variables']",
        ]);
    } else if deps_debug {
        conan.args(["-s:h", "build_type=Debug"]);
    } else {
        conan.args(["-s:h", "build_type=Release"]);
    }

    let output = conan.output().unwrap_or_else(|problem| {
        panic!("Conan 2 must be installed and on the PATH (`pip install conan`): {problem}")
    });
    if !output.status.success() {
        panic!(
            "conan install failed:\n{}",
            String::from_utf8_lossy(&output.stderr)
        );
    }
    serde_json::from_slice(&output.stdout)
        .unwrap_or_else(|problem| panic!("conan install did not print JSON: {problem}"))
}

/// The components of the packages of the host context.
fn components(graph: &Value) -> Vec<Component> {
    let nodes = graph["graph"]["nodes"]
        .as_object()
        .expect("the result of conan install has the nodes of the graph");
    let mut result = Vec::new();
    for (id, node) in nodes {
        // Node 0 is this project; build tools (CMake, ...) are in the build context.
        if id == "0" || node["context"] != "host" {
            continue;
        }
        let package = node["name"]
            .as_str()
            .expect("a package of the graph has a name");
        let Some(parts) = node["cpp_info"].as_object() else {
            continue;
        };
        for (part, info) in parts {
            let needs = strings(&info["requires"])
                .into_iter()
                // A name without a package means a component of the same package.
                .map(|need| {
                    if need.contains("::") {
                        need
                    } else {
                        format!("{package}::{need}")
                    }
                })
                .collect();
            result.push(Component {
                name: format!("{package}::{part}"),
                include_dirs: strings(&info["includedirs"]),
                lib_dirs: strings(&info["libdirs"]),
                libs: strings(&info["libs"]),
                system_libs: strings(&info["system_libs"]),
                frameworks: strings(&info["frameworks"]),
                needs,
            });
        }
    }
    result
}

/// Orders the components so that each one comes before the components it needs, which is
/// the order a linker that reads libraries once (GNU ld) wants.
fn link_order(components: &[Component]) -> Vec<&Component> {
    fn visit<'a>(
        name: &str,
        components: &'a [Component],
        done: &mut BTreeSet<String>,
        order: &mut Vec<&'a Component>,
    ) {
        // A package without components is named `package::package` by the ones that need it.
        let package = name.split("::").next().unwrap_or(name);
        let root = format!("{package}::root");
        let Some(component) = components
            .iter()
            .find(|other| other.name == name)
            .or_else(|| components.iter().find(|other| other.name == root))
        else {
            return; // a build tool, not in the list
        };
        if !done.insert(component.name.clone()) {
            return;
        }
        for needed in &component.needs {
            visit(needed, components, done, order);
        }
        order.push(component);
    }

    let mut done = BTreeSet::new();
    let mut order = Vec::new();
    for component in components {
        visit(&component.name, components, &mut done, &mut order);
    }
    // `visit` puts a component after what it needs; the linker wants the opposite.
    order.reverse();
    order
}

fn main() {
    let native_dir = PathBuf::from(cargo_variable("CARGO_MANIFEST_DIR")).join("../..");
    let conan_dir = native_dir.join("conan");
    let kernels_dir = native_dir.join("cpp/alyvix_kernels");
    let out_dir = PathBuf::from(cargo_variable("OUT_DIR"));
    // A folder is watched with every file in it.
    println!("cargo::rerun-if-changed={}", conan_dir.display());
    println!("cargo::rerun-if-changed={}", kernels_dir.display());

    let graph = conan_install(&conan_dir, &out_dir);
    let components = components(&graph);

    // The kernels follow the Cargo profile: `cc` reads the optimisation level and the debug
    // setting from the environment Cargo gives to build scripts. Debug information stays in
    // the object files (/Z7 on Windows), so it reaches the final library.
    let mut kernels = cc::Build::new();
    kernels
        .cpp(true)
        .std("c++17")
        // The Microsoft compiler unwinds C++ exceptions only when it is asked to, and the
        // kernels catch the exceptions of the libraries.
        .flag_if_supported("/EHsc")
        .include(&kernels_dir);
    for source in KERNEL_SOURCES {
        kernels.file(kernels_dir.join(source));
    }
    for component in &components {
        kernels.includes(&component.include_dirs);
    }
    kernels.compile("alyvix_kernels");

    for component in link_order(&components) {
        for folder in &component.lib_dirs {
            println!("cargo::rustc-link-search=native={folder}");
        }
        for library in &component.libs {
            println!("cargo::rustc-link-lib=static={library}");
        }
        for library in &component.system_libs {
            println!("cargo::rustc-link-lib=dylib={library}");
        }
        for framework in &component.frameworks {
            println!("cargo::rustc-link-lib=framework={framework}");
        }
    }
    if cargo_variable("CARGO_CFG_TARGET_OS") == "windows" {
        // `opencv_core` calls CoCreateGuid, but its recipe does not list this library.
        println!("cargo::rustc-link-lib=dylib=ole32");
    }
}
