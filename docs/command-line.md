<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# The command line

Every command of `alyvix` with an example, the options of `alyvix run`, and the exit code
of each command. Some commands have a document of their own:
[Nagios output](nagios-output.md), [sending a report](sending-reports.md),
[converting scripts](converting-scripts.md) and
[extra packages](code-nodes.md#extra-packages).

```sh
alyvix --version
python -m alyvix --version      # the same command
alyvix browsers install         # the browser binaries: chromium, or the names that follow
alyvix browsers installed       # whether the binaries are there, without a download: 0 they are, 1 they are not
alyvix browsers check           # starts the browser as a run does: 0 with its sandbox, 3 only without it, 1 not at all
alyvix packages install login.alyvix    # the Python packages that its code asks for
alyvix packages install login.alyvix --hashes hashes.json   # the same, each file checked by its SHA-256
alyvix packages install --hashes hashes.json   # the packages that hashes.json names, without a test case
alyvix run login.alyvix -p base_url=https://example.com    # runs it and prints its measures
alyvix run login.alyvix --output nagios   # the same run as a Nagios check: one status line
alyvix validate login.alyvix    # the problems of a test case file, and what it needs to run
alyvix convert login.py         # writes login.alyvix from a Python script of the browser library
alyvix convert login.spec.ts    # the same from a TypeScript or JavaScript script
alyvix convert login.py --as-script   # keeps the script, or a pytest file, as it is: one node runs it
alyvix report show login_20261203_092000_000_UTC+0100.report.alyvix   # summary of a report
alyvix report push login_20261203_092000_000_UTC+0100.report.alyvix --server https://alyvix.example.com --tenant acme   # sends it to a server
alyvix run login.alyvix --server https://alyvix.example.com --tenant acme   # runs it, then sends its report
alyvix session --stdio          # the protocol of a host program, on standard input and output
```

`alyvix run` prints one line for each measure when it is complete (status, time, name), the
lines that the test case writes in its log and the warnings and errors of the log of the run,
and at the end the exit of the run. Its exit code
is the state of the run, as a monitoring check gives it: 0 ok, 1 warning, 2 critical, 3 failed
or not able to run. An option or an argument that the command cannot take (also `--server`
without `--tenant`) is told by the usage text, with the code 2. `-p NAME=VALUE` gives a parameter (a text as it is, another type as JSON
writes it: `5`, `true`, `[1, 2]`; for a file parameter, the path of the file);
`--params-file FILE` reads the values from a JSON object.
The value of a secret parameter is never written on the command line: it comes from the
parameters file, or the command asks for it at the terminal without showing it, when the
standard input is a terminal. `--headed`
shows the browser window. Ctrl+C asks the run to stop: the `exit` graph still runs.

Every run writes a report file, named after the test case and the start of the run, and the
last line of the command names it. The file goes next to the test case, or into the folder of
`--output-dir`, which is made when it does not exist. It holds the screenshots and the artifacts
of the run that the settings of the test case ask for (see
[Screenshots and artifacts of a run](report-file.md#screenshots-and-artifacts-of-a-run)).

No command prints the technical log of the program; `--verbose`, on every command, sends it to
the standard error, to find a problem. When the program itself fails, a command says only that
something went wrong and ends with the code 3; the details are in that log.

`alyvix validate` ends with the code 0 when the test case can run, 1 when it has problems (one
line for each: the graph, the node and the pin, the message, the code of the problem) and 2
when the file cannot be used.

`alyvix report show` prints the name of the test case, the start, the duration, the exit and
the state, the failure, and every measure of the run with its status, as a tree:

```text
Test case: portal_login
Started:   2026-12-03T08:20:00.000Z (time zone of the host: UTC+01:00)
Duration:  10.412 s
Exit:      failed (state 3)
Failure:   The page did not finish loading within 10 seconds. [web_timeout]
Measures:
  main               failed           10004.0 ms
    Login            failed           10001.0 ms
      open_login     timed_out        10000.0 ms  [web_timeout]
      fill Password  not_executed
  fail               ok                   1.0 ms
  exit               ok                   1.0 ms
```

It ends with the code 0 when the summary was printed and 2 when the file cannot be used.

## Exit codes

| Command | Exit codes |
| --- | --- |
| `alyvix run` | 0 ok, 1 warning, 2 critical, 3 failed or not able to run; with `--server`, 3 also when the server does not have the run; with `--output nagios`, a run that failed is 2 (critical) |
| `alyvix validate` | 0 the test case can run, 1 it has problems, 2 the file cannot be used |
| `alyvix report show` | 0 the summary was printed, 2 the file cannot be used |
| `alyvix report push` | 0 the server has the run, 3 it does not |
| `alyvix convert` | 0 the test case was written, 2 the script cannot be used or a file cannot be written |
| `alyvix packages install` | 0 installed, 1 not installed, 2 a file cannot be used, 3 a file has none of the hashes of its package, 4 the installer did not end in time |
| `alyvix browsers install` | 0 installed, 1 not installed |
| `alyvix browsers installed` | 0 the binaries are there, 1 they are not |
| `alyvix browsers check` | 0 the browser starts with its sandbox, 3 only without it, 1 not at all |
| `alyvix session --stdio` | 0 after `shutdown` or when the host closes its side, 1 when a message cannot be read |

Every command ends with 2 when its options cannot be used, and with 3 when the program itself
fails.
