<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Nagios output

`alyvix run FILE --output nagios` makes the run a Nagios check (also for Icinga and the other
programs that read the same format). The standard output then holds one line only, in the form
of the Nagios plugin guidelines, `STATE - text | performance data`; the messages that tell a
problem stay on the standard error. The exit code is the state of the line.

```text
WARNING - portal_login ended warning: "Log in" took 2412.5 ms, over its warning limit of 2000 ms | portal_login=5120.25ms 'Log in'=2412.5ms;2000;5000 Search=U
```

- **The state**: `OK`, `WARNING` or `CRITICAL`. A run that failed is `CRITICAL` (exit code 2),
  as a measure over its critical limit is: what the test case watches does not work. Without
  the option the exit code of a run that failed is 3, so that a script can tell the two apart.
  `UNKNOWN` (exit code 3) is for a check that could not be made: see below.
- **The text**: the name of the test case and how the run ended. A run that failed names the
  first measure that failed, with the message and the code of the failure; a warning or a
  critical run names the slowest measure over the limit of that state.
- **The performance data**, after `|`: first the duration of the run, labelled with the name
  of the test case, then each measure that the test case marks "always reported" (the setting
  `always_reported` of the measure of an event graph, a group, a node or a function; the setting
  of a function is the one of each node that calls it). Each value is in milliseconds, followed
  by the warning and the critical limit of the measure when it has them (`2000;5000`, or
  `;5000` with only a critical limit).
- **Always the same labels.** The list comes from the test case, not from what the run did,
  so every run of a test case prints the same labels in the same order. A measure that did not
  run (not reached, a branch that was not taken, a run that failed before it) and a measure
  that failed have the value `U`, the "unknown" of the format, so that a graph of the measure
  has a gap and no false value. A measure that ran more than once, in a loop or in a function
  called twice, gives the value of its last run. The measures that are not marked are never
  printed, wherever they are.
- **Labels.** A label with a character other than letters, digits, `_`, `.` and `-` is between
  single quotes, and a single quote in it is written twice. A label cannot hold `=`: it becomes
  `_`. A line end or `|` in a name becomes a space. When two measures have the same name, the
  second label gets ` (2)`, the third ` (3)`, in the order of the test case.

A test case that cannot run (a file that cannot be read, a test case with problems, a wrong
parameter, `--server` without `--tenant`) prints one line, `UNKNOWN - ` and what is wrong, and
ends with 3; so does an error of the program. An option that the command does not know is
still told by the usage text and the code 2, before the command knows that it is a check.
With `--server`, a run that could not be sent to the server is `UNKNOWN` too, with its
measures, and the reason is on the standard error.
