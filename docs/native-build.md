<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Building the native vision layer

The vision and text reading of Alyvix must give the same results as Alyvix 3, so they use the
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
| Conan 2 | `python -m pip install --group native` installs the version the project is checked with. The `conan` command must be on the `PATH` when Cargo runs. A build of the Python package (`pip install .`, `pip wheel .`) installs Conan by itself, only for the build (`[build-system]` in `pyproject.toml`) |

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
debug and in the release profile, on every push. The wheels of all five targets are built by
`.github/workflows/wheels.yml`, only when it is started by hand or for a version tag, and are
kept as artifacts of the run; nothing is published.

| Target | Machine | How the wheel is built |
| --- | --- | --- |
| `windows-x64` | `windows-latest` | maturin on the machine |
| `linux-x64` | `ubuntu-latest` | maturin in a `manylinux_2_28` container, so the wheel runs on old and new distributions |
| `linux-arm64` | `ubuntu-24.04-arm` | the same, on an arm64 machine: nothing is cross-compiled |
| `macos-arm64` | `macos-latest` | maturin on the machine, for macOS 11 or newer (`MACOSX_DEPLOYMENT_TARGET`, also for the libraries that Conan builds) |
| `macos-x64` | `macos-26-intel` | the same, on an Intel machine |

Each wheel uses the stable ABI (`abi3`), so one wheel serves Python 3.12 and newer. Before it is
kept, the installation test (`tests/installation/run.py`) checks what it holds and runs a test
case with it, on the machine that built it.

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

How to build the Python module with the debug profile and stop in Python, Rust and C++ in one
session: [debugging.md](debugging.md).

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
  must free. The only exception is an OCR engine, which the caller gives back with
  `ax_ocr_close`.
- When a kernel fails it writes a short English text into the `ax_error` of the caller. The
  text is for the technical log, not for the user of a test case.

| Kernel | Port of (Alyvix 3) | What it gives |
| --- | --- | --- |
| `ax_get_versions` | | The versions of OpenCV, Tesseract and Leptonica |
| `ax_to_gray` | The gray picture of `EngineManager.worker` | The gray form of a screenshot |
| `ax_match_template` | `ImageManager.find`, `alyvix/core/engine/image.py` | The places where a template matches, with the colour check and the score; and the best score of the area, also under the likelihood (not in Alyvix 3) |
| `ax_find_rectangles` | `RectangleManager.find`, `alyvix/core/engine/rectangle.py` | The closed outlines of a size inside the limits |
| `ax_ocr_open`, `ax_ocr_close` | The start of Tesseract in `TextManager._find_sub`, `alyvix/core/engine/text.py` | An OCR engine: Tesseract with the data of one language |
| `ax_ocr_words`, `ax_ocr_copy_words` | The reading of `TextManager._find_sub` | The words of an area of a screenshot: text, rectangle and confidence |
| `ax_auto_contour` | `ContouringManager.auto_contouring` and its readers, `alyvix/core/contouring.py` | The boxes of pictures, of rectangles and of text that the editor offers, with the settings of `ContouringManager` |

A search writes at most as many results as the caller has room for and always says how many it
found, so the caller can call again with more room. `ax_auto_contour` does the same for each of
its three lists (`ax_rectangle_list`). A kernel is a port line by line: the calls
of OpenCV, their arguments and their order are the ones of Alyvix 3, and the golden corpus
(`tools/golden/README.md`) fails when a result changes.

## Reading text

`ocr.cpp` reads the words of an area as Alyvix 3 does: the area is made two times larger with
cubic interpolation, turned to red, green, blue, and read by Tesseract as one page at 96 dots
per inch (the resolution of the picture file that the Tesseract wrapper of Alyvix 3 makes).
What Alyvix 3 then does with the words (regular expressions, numbers, dates) is Python code
and is not in the kernels: it is in `alyvix.ocr`.

- **An engine is kept.** `ax_ocr_open` loads the language data, which takes much longer than a
  reading, so the caller opens an engine once and reads many pictures with it. An engine works
  for one thread at a time; each thread has its own. Before every reading the engine forgets
  what it learned from the pictures before, so it reads as the new engine that Alyvix 3 opens
  each time.
- **The language data is given as bytes**, not as a folder name: the caller reads the file, so
  a folder with any character in its name works, and Tesseract itself never opens a file.
- **`ax_ocr_words` keeps the words in the engine** and says how much room they need;
  `ax_ocr_copy_words` copies them into buffers of the caller. So a picture is never read twice
  for lack of room.
- **The language files** are `eng`, `deu`, `fra` and `ita` in `alyvix/ocr/tessdata`
  (`<name>.traineddata`), the files of Alyvix 3. Their licence note is `COPYING` in the same
  folder. A text component and the node Read text choose one of them by its name; a text is
  read with one language at a time.
- **Not ported:** `TextManager._find_main`, which reads text inside the text boxes of the
  contouring. Alyvix 3 never reaches it, because a text is never a main component.

### The libraries are silent

Tesseract and Leptonica write messages on the standard error: at the start of an engine, for a
page without text, for a picture that is too small, for language data they cannot use. That
stream belongs to the host of the engine, so in version 1 **these messages are dropped**: the
first `ax_ocr_open` of a process calls `setMsgSeverity(L_SEVERITY_NONE)` of Leptonica and sets
the Tesseract variable `debug_file` to the null device. Both settings are for the whole
process. A failure is still reported, by the status of the kernel and its `ax_error`.

`tests/silence.rs` starts a second process that uses the kernels in those ways, and fails when
that process wrote one byte on the standard output or the standard error.

When an OCR problem needs the messages, the change is: for Leptonica, a function given to
`leptSetStderrHandler` that hands each message to the Alyvix log, with a severity other than
`L_SEVERITY_NONE`; for Tesseract, which has no such function, a `debug_file` that the log then
reads. Neither was tried.

To add a kernel: write its source file in `native/cpp/alyvix_kernels`, add the file name to
`KERNEL_SOURCES` in `build.rs`, declare the function in `alyvix_kernels.h` and in `src/lib.rs`,
and test it from Rust.

## The safe interface: `alyvix-vision`

`native/crates/alyvix-vision` is the only crate that calls the kernels. It has `unsafe` only
around those calls, and gives:

| Part | What it adds to the kernels |
| --- | --- |
| `Screenshot` | Owns the blue, green, red bytes and the gray form, made once with `ax_to_gray`. The sizes are checked when it is made. `crop` cuts a template out of it |
| `ImageSearch`, `RectangleSearch` | One component in the whole screenshot or in an area. The rule "as many results as fit, then call again with more room" is hidden inside |
| `auto_contour` | The contouring with `CONTOUR_PARAMETERS`, the one parameter set of Alyvix 3; only the scaling factor changes |
| `OcrEngine`, `Language` | An engine is closed when it is dropped. It can move to another thread (`Send`) but is not shared (`Sync`): every reading takes `&mut self`. The language data is bytes in an `Arc<[u8]>`, so the threads share one copy until each engine makes its own |
| `find_object` | The search of an object, `EngineManager.worker` of Alyvix 3: see below |
| `Error` | One error type. A kernel failure keeps the name of the kernel, its status and its English text, for the technical log |

```mermaid
flowchart TB
    CALLER["Caller: groups, screenshot, read_text"]
    MAIN["ImageSearch or RectangleSearch: the main on the whole screenshot"]
    REGION["Region: moved with the main, sides without limit, cut to the screenshot"]
    SUBSEARCH["ImageSearch or RectangleSearch in the area"]
    ENGINE["OcrEngine of this thread for the language"]
    READTEXT["read_text of the caller"]
    FOUND["ObjectFound: every main with its subs"]
    APPEARED["ObjectFound.appeared"]
    CALLER -->|"each group"| MAIN
    MAIN -->|"each place of the main"| REGION
    REGION -->|"image or rectangle sub: the area"| SUBSEARCH
    REGION -->|"text sub: the area"| ENGINE
    ENGINE -->|"words, region before and after the cut"| READTEXT
    SUBSEARCH -->|"first place, or none"| FOUND
    READTEXT -->|"place of the sub, or none"| FOUND
    FOUND -->|"the first main of each group that has all its subs"| APPEARED
```

*How `find_object` looks for an object in one screenshot. Every place of every main is
kept, and for each one every sub is searched: the result is the one of Alyvix 3, which keeps
them all as well.*

- **Any number of groups and of subs.** Groups and subs are lists. Alyvix 3 has three groups
  of a main and up to four subs; for those the result is the same, and the golden corpus checks
  it. An empty group of Alyvix 3 is simply not given.
- **A text is never a main.** `MainComponent` has only images and rectangles, as the worker of
  Alyvix 3 and its editor allow.
- **Results near an earlier one are dropped inside the kernels**, because in Alyvix 3 that
  step is woven into the search; the crate does not do it again.
- **What a text means is decided by the caller.** Alyvix 3 decides with Python patterns
  (regular expressions, numbers, dates, maps), and that code stays in Python. For every
  reading of a text sub, `find_object` calls the function `read_text` of the caller with the
  words, the region before the cut (the `roi` of Alyvix 3) and the area that was read; the
  function answers with the place of the sub or "not found", and may return an error that
  stops the search. Alyvix 3 counts a reading without a pattern as found even without words,
  at the place `(0, 0, 0, 0)`: that answer is the caller's too.
- **One engine for each thread.** A text sub is read with an engine that belongs to the thread
  (a thread-local list, one engine for each language name): it is opened at the first
  reading of the thread, kept for the next ones and closed when the thread ends. Other data
  for the same language name replaces the engine. So several threads can search objects at
  the same time, each with its own Tesseract.
- **An object appears** when every group has a main with all its subs; `appeared` gives the
  first such main of each group, the one Alyvix 3 acts on. An object without groups never
  appears.
- **The best score of each image component** is in `scores`, found or not: for a main, the
  best of its search on the whole screenshot; for a sub, the best of its searches around every
  place of the main. A sub that was never searched, a rectangle and a text have none. It is
  the highest value of the comparison, before the likelihood and the colours are checked, and
  costs no second search: the kernel keeps it while it reads the values it reads anyway.

## The Python bindings

`native/crates/alyvix-py/src/vision.rs` gives `alyvix-vision` to Python; `lib.rs` adds its names
to the module `alyvix._native`, and `alyvix/_native.pyi` gives their types. Only `alyvix.cv`
uses them.

| Name in `alyvix._native` | What it is in `alyvix-vision` |
| --- | --- |
| `Screenshot(picture)`, `Screenshot.from_jpeg(data)` | `Screenshot`, from a `Picture` (red, green, blue) or from a frame of the browser screencast, decoded by the crate `zune-jpeg` in `alyvix-py`. `crop(area)` gives a `Template` |
| `ImageSearch(template, likelihood, match_colors)`, `RectangleSearch(min_width, max_width, min_height, max_height)` | The searches; `find(screen, area, scaling_factor)` gives every place, and for an image its score with the best score of the area |
| `Language(name, data)` | `Language`: the name and the bytes of the language data |
| `Region(area, unlimited)` | The region of a sub: `(dx, dy, width, height)` from the main, and the sides without limit |
| `Word` | A word that was read: `text`, `left`, `top`, `right`, `bottom`, `confidence` |
| `read_words(screen, language, area)` | The words of an area, read with the engine of the thread |
| `find_object(screen, groups, scaling_factor, read_text)` | `find_object`: every main of each group with its subs, the mains it appeared with, and the best score of each component |
| `auto_contour(screen, scaling_factor)` | `auto_contour`: the boxes of pictures, of rectangles and of text |
| `VisionError` | `Error`, with a `kind`: `invalid_input`, `kernel_failed` or `invalid_output` |

A rectangle is a tuple `(x, y, width, height)` in the pixels of the screenshot. Every search
and reading releases the GIL while it runs, so other Python threads go on meanwhile;
`find_object` takes the GIL again only to call `read_text`, the Python function that decides a
text sub, and an exception of that function stops the search and reaches the caller as it is.
The text of a `VisionError` is for the technical log: `alyvix.cv` turns it into a plain message
for the user.

## The parser of TypeScript and JavaScript

`native/crates/alyvix-py/src/syntax.rs` gives Python the syntax tree of a script:
`parse_script(source, tsx)` in `alyvix._native`. It uses the crates `tree-sitter` and
`tree-sitter-typescript` (MIT), whose C sources the `cc` crate compiles with the C compiler
that the build of the kernels needs anyway: there is nothing more to install. Only
`alyvix.convert.typescript` uses it.

A node of the tree is a tuple `(kind, field, named, start, end, line, children)`: the kind
of the grammar, the name the parent gives the node, whether the grammar names it (a bracket
is not named), its bytes in the UTF-8 text, its line from 1, and its children. A piece that
the parser could not read has the kind `ERROR`, a piece it had to add `MISSING`. The parser
runs without the GIL. The tree is walked with a cursor, not by recursion, and a script
nested more than 400 levels deep is refused with a `ValueError`.
