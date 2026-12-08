<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Building the native vision layer

The vision and text reading of Alyvix must give the same results as Alyvix 4, so they use the
same libraries: OpenCV and Tesseract (with Leptonica). They are C++ libraries, and the code
that calls them is C++ too: small functions with a C interface, called kernels. Everything is
built by one `cargo build` and linked statically, so the native module of Alyvix is one file.

```mermaid
flowchart LR
    CARGO["cargo build"]
    BUILD["alyvix-vision-sys/build.rs"]
    CONAN["conan install"]
    FILES["native/conan: conanfile.txt, conan.lock, profiles/"]
    CACHE["Conan cache of the user"]
    CC["cc crate"]
    KERNELS["native/cpp/alyvix_kernels: *.cpp, alyvix_kernels.h"]
    SYS["alyvix-vision-sys: extern declarations (src/lib.rs)"]
    CARGO -->|"runs"| BUILD
    BUILD -->|"profile of the target, lock file, result as JSON"| CONAN
    FILES -->|"packages, options, exact revisions, compiler settings"| CONAN
    CONAN -->|"downloads the sources and builds what is missing"| CACHE
    CONAN -->|"include folders, library folders, libraries, system libraries"| BUILD
    BUILD -->|"sources and include folders, settings of the Cargo profile"| CC
    KERNELS -->|"are compiled by"| CC
    CC -->|"static library alyvix_kernels"| SYS
    BUILD -->|"link lines, a component before what it needs"| SYS
    CACHE -->|"static libraries of OpenCV, Tesseract, Leptonica"| SYS
```

*What happens when Cargo builds the crate `alyvix-vision-sys`. The build script asks Conan for
the libraries, compiles the kernels against them and tells Cargo what to link. The first build
on a machine compiles the libraries (5 to 15 minutes); later builds take them from the Conan
cache and need a few seconds.*

## What must be installed

| Tool | Notes |
| --- | --- |
| A C++17 compiler | The build tools of Visual Studio 2022 on Windows, GCC on Linux, the Apple compiler on macOS. The Conan profile takes the version that is installed |
| CMake | Used by Conan to build the libraries |
| Conan 2 | `python -m pip install --group native` installs the version the project is checked with. The `conan` command must be on the `PATH` when Cargo runs |

Nothing has to be configured in Conan: the profiles are in the repository, so `conan profile
detect` is not needed.

On Windows the libraries are built with Ninja, which Conan brings as a package. The project
files of Visual Studio need a CMake that knows the installed Visual Studio, and a recipe that
brings an older CMake fails with a newer Visual Studio.

## The libraries

They are listed in `native/conan/conanfile.txt` with their options, and `native/conan/conan.lock`
fixes the exact revision of every recipe.

| Package | Settings |
| --- | --- |
| `opencv/4.14.0` | Static. Only the modules `core` and `imgproc`: no codec, no video, no window system |
| `tesseract/5.5.3` | Static. The library only: no training tools, no libcurl, no libarchive |
| `leptonica/1.87.0` | Static. Every picture format off: Tesseract gets its pixels from memory |
| `libtiff/4.6.0` | On Windows only, where the Tesseract recipe always asks for it. Every compression off |
| `zlib/1.3.1` | Asked by `opencv_core` |

To change a version or an option, edit `conanfile.txt` and make the lock file again, once for
each profile, so that it holds the packages of every target:

```sh
cd native/conan
conan lock create . --profile:all profiles/windows-x64 -s:a build_type=Release -s:a compiler.runtime=static --lockfile-out conan.lock
conan lock create . --profile:all profiles/linux-x64 -s:a build_type=Release --lockfile conan.lock --lockfile-partial --lockfile-out conan.lock
```

and the same as the second line for `linux-arm64`, `macos-arm64` and `macos-x64`. On a machine
with another compiler than the one of the profile, add a version by hand (for example
`-s:a compiler.version=13`): the lock file does not depend on it.

## The targets

The build script takes the profile from the target Cargo builds for, and the profile of the
machine that builds from the host of Cargo.

| Profile in `native/conan/profiles` | Target | Compiler |
| --- | --- | --- |
| `windows-x64` | Windows on x64 | Microsoft compiler |
| `linux-x64` | Linux on x64 | GCC |
| `linux-arm64` | Linux on arm64 | GCC |
| `macos-arm64` | macOS on Apple silicon | Apple compiler |
| `macos-x64` | macOS on Intel processors | Apple compiler |

The continuous integration builds and tests `windows-x64`, `linux-x64` and `macos-arm64`, in the
debug and in the release profile. `linux-arm64` and `macos-x64` are written and locked, and are
built for the first time with the wheels of every platform.

## Debug and release

The kernels follow the Cargo profile: `cargo build` gives no optimisation and full debug
information, `cargo build --release` gives an optimised build. OpenCV and Tesseract are release
builds in both cases: a debug build of OpenCV is many times slower, and on Windows Rust always
links the release C runtime.

| Variable | Effect |
| --- | --- |
| `ALYVIX_NATIVE_DEPS_DEBUG=1` | OpenCV and Tesseract with debug information and without optimisation, to step into them with a debugger. They are built once more and kept beside the optimised ones in the Conan cache |
| `ALYVIX_NATIVE_OFFLINE=1` | Conan may not use the network. The build fails when a package is not in the cache |

On Windows the C and C++ runtime is linked statically (`.cargo/config.toml`), and the build
script asks Conan for libraries built the same way. The module then needs no runtime DLL that
Python does not bring.

## A build machine without network

Fill the Conan cache on a machine of the same kind that has network, and carry it over. The
first command of Conan saves every package of the cache of the user:

```sh
cargo build --manifest-path native/Cargo.toml --release      # with network
conan cache save "*/*:*" --file alyvix-native-deps.tgz

conan cache restore alyvix-native-deps.tgz                   # on the other machine
ALYVIX_NATIVE_OFFLINE=1 cargo build --manifest-path native/Cargo.toml --release
```

## The C interface of the kernels

`native/cpp/alyvix_kernels/alyvix_kernels.h` is the only border between C++ and Rust, and
`native/crates/alyvix-vision-sys/src/lib.rs` repeats it as Rust declarations.

- A kernel returns `AX_OK` or another value of `ax_status`. No C++ exception leaves a kernel:
  `guarded` in `guard.h` turns it into `AX_LIBRARY_ERROR`.
- Every buffer and structure belongs to the caller. A kernel gives back nothing that the caller
  must free.
- When a kernel fails it writes a short English text into the `ax_error` of the caller. The
  text is for the technical log, not for the user of a test case.

| Kernel | Port of (Alyvix 4) | What it gives |
| --- | --- | --- |
| `ax_get_versions` | | The versions of OpenCV, Tesseract and Leptonica |
| `ax_to_gray` | The gray picture of `EngineManager.worker` | The gray form of a screenshot |
| `ax_match_template` | `ImageManager.find`, `alyvix/core/engine/image.py` | The places where a template matches, with the colour check and the score |
| `ax_find_rectangles` | `RectangleManager.find`, `alyvix/core/engine/rectangle.py` | The closed outlines of a size inside the limits |
| `ax_auto_contour` | `ContouringManager.auto_contouring` and its readers, `alyvix/core/contouring.py` | The boxes of pictures, of rectangles and of text that the editor offers, with the settings of `ContouringManager` |

A search writes at most as many results as the caller has room for and always says how many it
found, so the caller can call again with more room. `ax_auto_contour` does the same for each of
its three lists (`ax_rectangle_list`). A kernel is a port line by line: the calls
of OpenCV, their arguments and their order are the ones of Alyvix 4, and the golden corpus
(`tools/golden/README.md`) fails when a result changes.

To add a kernel: write its source file in `native/cpp/alyvix_kernels`, add the file name to
`KERNEL_SOURCES` in `build.rs`, declare the function in `alyvix_kernels.h` and in `src/lib.rs`,
and test it from Rust.
