<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Debugging Python, Rust and C++ in one session

The vision of Alyvix crosses three languages in one process: Python code (`alyvix.cv`,
`alyvix.ocr`) calls the extension module `alyvix._native` (Rust), which calls the C++ kernels,
which call OpenCV and Tesseract. In Visual Studio Code one session can stop in all three. The
Python debugger starts the program, and a native debugger is attached to the same process.
`.vscode/launch.json` holds the configurations.

```mermaid
flowchart LR
    subgraph editor ["Visual Studio Code"]
        PYDBG["Python: alyvix run, Python: pytest of the current file (debugpy)"]
        NATDBG["Native: attach (cppvsdbg on Windows, lldb elsewhere)"]
    end
    subgraph process ["One Python process"]
        PY["alyvix: Python code"]
        NATIVE["alyvix._native: Rust crates"]
        KERNELS["native/cpp/alyvix_kernels: C++ kernels"]
        LIBS["OpenCV, Tesseract, Leptonica"]
    end
    SYMBOLS["native/target/debug: _native.pdb"]
    PYDBG -->|"starts the process, stops at Python breakpoints"| PY
    NATDBG -->|"attaches by process id, stops at Rust and C++ breakpoints"| NATIVE
    PY -->|"calls"| NATIVE
    NATIVE -->|"calls through the C interface"| KERNELS
    KERNELS -->|"calls, statically linked"| LIBS
    NATDBG -->|"reads the symbols of the module (Windows)"| SYMBOLS
```

*Two debuggers, one process. The Python debugger owns the start of the program; the native
debugger joins it later and sees the Rust code, the kernels and, with the debug build of the
libraries, OpenCV and Tesseract.*

## The configurations

| Name | Extension | What it does |
| --- | --- | --- |
| `Python: alyvix run` | Python Debugger (`ms-python.debugpy`) | Runs `python -m alyvix run` on a test case file that it asks for |
| `Python: pytest of the current file` | Python Debugger | Runs the tests of the file open in the editor, for example `tests/test_vision_golden.py` |
| `Native: attach (Windows)` | C/C++ (`ms-vscode.cpptools`) | Attaches the Microsoft debugger (`cppvsdbg`) to a process that you pick |
| `Native: attach (Linux, macOS)` | CodeLLDB (`vadimcn.vscode-lldb`) | Attaches `lldb` to a process that you pick. **Not tried yet** |

The Python configurations use the interpreter selected in the editor: select the one of the
development environment (`.venv`).

## 1. Build the debug profile

`pip install -e .` builds the extension module optimised. For debugging, build it with the
`dev` profile of Cargo: the Rust crates of the workspace and the C++ kernels are then compiled
without optimisation and with full debug information (see "Debug and release" in
[native-build.md](native-build.md)).

```sh
MATURIN_PEP517_ARGS="--profile dev" python -m pip install -e .
```

In PowerShell:

```powershell
$env:MATURIN_PEP517_ARGS = "--profile dev"; python -m pip install -e .; Remove-Item Env:MATURIN_PEP517_ARGS
```

- OpenCV and Tesseract stay optimised builds without symbols. To step into them too, set
  `ALYVIX_NATIVE_DEPS_DEBUG=1` for the same command. The first such build compiles them again,
  which takes 5 to 15 minutes; afterwards they come from the Conan cache, beside the optimised
  ones.
- The Rust crates that are not part of the workspace stay optimised (`[profile.dev.package."*"]`
  in `native/Cargo.toml`): the picture codecs are too slow without it.
- Run the same command again after a change to the Rust or C++ code. `python -m pip install -e .`
  without the variable brings back the optimised module.

On Windows the module names its symbol file `_native.pdb` without a folder, and the file stays
in `native/target/debug`. The debugger looks for it next to the module, in `alyvix/`, where it
is not, so the Windows configuration gives it that folder (`symbolSearchPath`).

## 2. Start a session (Windows)

1. Set a Python breakpoint before the native call you want to follow, for example where
   `alyvix/cv/search.py` starts a search, and the native breakpoints: a kernel in
   `native/cpp/alyvix_kernels` (for example `ax_match_template` in `image.cpp`) or a Rust
   function (for example `ImageSearch::find` in `native/crates/alyvix-vision/src/search.rs`).
2. Start `Python: pytest of the current file` or `Python: alyvix run`, and wait until it stops
   at the Python breakpoint.
3. In the Debug Console, write `import os; os.getpid()`: this is the process to attach to.
4. Start `Native: attach (Windows)` and pick the process with that id. In a virtual environment
   on Windows there are two `python.exe` processes: the one of the environment is a small
   launcher that starts the real interpreter as a second process. Only the id that `getpid`
   gave is the right one.
5. Continue the Python session (F5). The native debugger stops at the Rust and C++ breakpoints;
   the Call Stack panel shows both sessions. Each debugger stops only in its own code: a step
   in Python does not go into Rust, so put a breakpoint on the other side.

## What works where

- **Windows.** Done by the owner in spike S5 with Visual Studio Code, as described above. With
  the module of the debug profile, a breakpoint on `ax_match_template` was also checked with the
  console debugger of the Windows SDK (`cdb`) and the same symbol folder: it stopped at
  `image.cpp` line 55, with the Rust frames below it down to `search.rs` and the PyO3 entry
  point, each with its source line.
- **Linux and macOS: not tried.** `Native: attach (Linux, macOS)` is the configuration that
  should work, with the same steps; on these systems the `python` of a virtual environment is a
  link to the interpreter, so there is one process. What is expected to matter:
  - On Linux, many distributions let a debugger attach only to its own child processes
    (`/proc/sys/kernel/yama/ptrace_scope` is `1`). For the session, `sudo sysctl
    kernel.yama.ptrace_scope=0` allows the attach.
  - On macOS the debug information of the Rust code stays in the object files under
    `native/target/debug`, so that folder must stay as the build left it. The first attach asks
    for the permission of the developer tools.
  - The C/C++ extension can attach as well (`cppdbg` with `gdb` on Linux, `lldb` on macOS);
    it was not tried either.
