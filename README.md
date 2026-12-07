# Alyvix runtime

Alyvix monitors and automates web applications and measures how long each step takes. A test case
is a graph of nodes (browser actions, computer vision and text reading on page pictures, flow
control, custom Python code). This repository holds the runtime that executes test cases, its
native code, and the specification of the file formats.

The Python distribution is called `alyvix-alpha` and is imported as `alyvix`. It is a new product
line: it does not replace Alyvix 4 and must be installed in its own environment.

> **Status:** early development. The repository builds, installs and runs its command line; the
> packages and crates below are added step by step.

## Architecture

```mermaid
flowchart TB
    subgraph python ["Python package: alyvix"]
        CLI["alyvix.cli: the alyvix command"]
        INIT["alyvix: public names, version"]
        NATIVE["alyvix._native: extension module"]
    end
    subgraph rust ["Cargo workspace: native/"]
        PY["alyvix-py: PyO3 bindings"]
        FORMAT["alyvix-format: test case and report archives"]
        IMGSTORE["alyvix-imgstore: screenshot store codec"]
    end
    SERVER["Alyvix server (other repository)"]
    CLI -->|"reads the version"| INIT
    INIT -->|"imports"| NATIVE
    PY -->|"is compiled into"| NATIVE
    PY -.->|"will expose"| FORMAT
    PY -.->|"will expose"| IMGSTORE
    SERVER -.->|"Git dependency, pinned revision"| FORMAT
    SERVER -.->|"Git dependency, pinned revision"| IMGSTORE
```

*The parts that exist today and how they depend on each other. A dotted arrow is a dependency that
is planned and not written yet. The graph interpreter is Python; heavy work (archives, screenshot
encoding, later vision and text reading) is Rust, reached through the single extension module
`alyvix._native`. The two format crates have no Python dependency because the server uses them
too.*

```mermaid
flowchart TB
    CALLER["Caller: bytes of a file"]
    subgraph format ["Crate alyvix-format"]
        ARCHIVE["lib.rs: Archive, Kind, Limits, detect"]
        CONTAINER["container.rs: strict ZIP reader, deterministic ZIP writer"]
        PATHS["paths.rs: closed list of entry names"]
        MANIFEST["manifest.rs: manifest.json, format version"]
        HASH["hash.rs: canonical forms, logic and content hash"]
    end
    CALLER -->|"Archive::read, Archive::to_bytes"| ARCHIVE
    ARCHIVE -->|"unpack and pack entries"| CONTAINER
    ARCHIVE -->|"is this name allowed for this kind?"| PATHS
    ARCHIVE -->|"parse and write manifests"| MANIFEST
    ARCHIVE -->|"hashes, verify, seal"| HASH
    MANIFEST -->|"SHA-256 values"| HASH
```

*The modules of `alyvix-format`. The crate works on bytes in memory and opens no file. The reader
refuses everything that is not exactly an Alyvix archive (names outside the known list, links,
entries that unpack to more than they declare); the writer gives the same bytes for the same
content. The rules are in [spec/archive.md](spec/archive.md).*

```mermaid
flowchart TB
    CALLER["Caller: pictures as RGB pixels, bytes of a store"]
    subgraph imgstore ["Crate alyvix-imgstore"]
        LIB["lib.rs: Picture, StoreWriter, Store"]
        DELTA["delta.rs: changed tiles, patches"]
        LAYOUT["layout.rs: header, frame table, patch list, rules"]
        CODEC["codec.rs: one image file to and from pixels"]
    end
    WEBP["webp crate (libwebp): writes WebP"]
    IMAGEWEBP["image-webp crate: reads WebP"]
    PNG["png crate: reads and writes PNG"]
    CALLER -->|"StoreWriter::push, finish"| LIB
    CALLER -->|"Store::open, rebuild, pictures"| LIB
    LIB -->|"which tiles differ from the previous picture?"| DELTA
    LIB -->|"read and write the table and the patch lists"| LAYOUT
    LIB -->|"encode, then decode again to check"| CODEC
    CODEC -->|"pixels given by the caller"| WEBP
    CODEC -->|"bytes of a store, not trusted"| IMAGEWEBP
    CODEC -->|"both directions"| PNG
```

*The modules of `alyvix-imgstore`. A picture is stored whole (key frame) or as the rectangles
that differ from the previous picture (delta frame), and is always rebuilt exactly: the writer
decodes what it wrote and compares the pixels, the reader checks a hash of the pixels. WebP files
are written by libwebp, which gives the smallest files, and read by a decoder written in Rust,
because the bytes of a store can come from anywhere. The rules are in
[spec/imgstore.md](spec/imgstore.md).*

```mermaid
flowchart LR
    SRC["Sources: alyvix/ and native/"]
    MATURIN["maturin (build backend)"]
    CARGO["cargo build of alyvix-py"]
    WHEEL["Wheel alyvix-alpha: abi3, Python 3.12 or newer"]
    VENV["Any virtual environment"]
    SRC -->|"pip wheel . or pip install ."| MATURIN
    MATURIN -->|"runs"| CARGO
    CARGO -->|"_native library"| MATURIN
    MATURIN -->|"packs Python files and _native"| WHEEL
    WHEEL -->|"pip install"| VENV
```

*How a wheel is built. One wheel per platform works on every Python from 3.12 on, because the
extension module uses the stable ABI.*

## Getting started

### Requirements

- Python 3.12 or newer
- A stable Rust toolchain (edition 2024, Rust 1.85 or newer) with `rustfmt` and `clippy`
- A C compiler (the build tools of Visual Studio on Windows, `gcc` or `clang` elsewhere): the
  WebP encoder, libwebp, is compiled from the sources that its crate brings
- pip 25.1 or newer (for dependency groups)

### Installation for development

```sh
python -m venv .venv
.venv/Scripts/activate          # Windows; on Linux and macOS: source .venv/bin/activate
python -m pip install --group dev -e .
```

The editable install compiles the Rust workspace and puts the extension module next to the Python
sources. Run the same command again after a change to the Rust code.

### Installation of a built wheel

```sh
python -m pip wheel . --no-deps -w dist
python -m venv another-venv
another-venv/Scripts/python -m pip install dist/alyvix_alpha-*.whl
```

## Usage

```sh
alyvix --version
python -m alyvix --version      # the same command
```

## Project structure

```text
alyvix/                    Python package
  __init__.py              public names and version
  __main__.py              python -m alyvix
  _native.pyi              types of the extension module
  cli/                     the alyvix command
native/                    Cargo workspace
  crates/alyvix-format     test case and report archives (also used by the server)
  crates/alyvix-imgstore   screenshot store codec (also used by the server)
  crates/alyvix-py         PyO3 bindings: the alyvix._native module
  deny.toml                allowed licenses and advisory checks of the Rust dependencies
spec/                      the file formats, see spec/README.md
  archive.md               the archive file: entries, refusals, writing, hashes
  schemas/                 JSON Schemas of the files inside a test case and a report archive
  nodes/                   descriptors of every node type
  fixtures/                valid examples, their archive files, and documents that must be refused
tests/                     Python tests
.github/workflows/ci.yml   checks on Windows and Linux
```

## Testing

All commands run from the repository root, inside the development environment.

| Check | Command |
| --- | --- |
| Python format | `ruff format --check .` |
| Python lint | `ruff check .` |
| Python types | `mypy` |
| Python tests | `pytest` |
| Python advisories | `pip-audit --local --skip-editable` |
| Rust format | `cargo fmt --manifest-path native/Cargo.toml --all --check` |
| Rust lint | `cargo clippy --manifest-path native/Cargo.toml --all-targets --locked -- -D warnings` |
| Rust tests | `cargo test --manifest-path native/Cargo.toml --locked` |
| Rust licenses and advisories | `cargo deny --manifest-path native/Cargo.toml check` |

The continuous integration runs the same commands on Windows and Linux. It also builds a wheel,
installs it alone in a new virtual environment and starts the command line from there.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). Every source file starts with its SPDX lines; a test
checks this.

The Rust dependencies have licenses that can be combined with it; `native/deny.toml` lists them
and the continuous integration checks them. One dependency brings C sources: the crate
`libwebp-sys` holds libwebp, which has a BSD 3-Clause license.
