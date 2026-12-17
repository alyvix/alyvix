<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Sending a report to an Alyvix Server

`alyvix report push FILE --server URL --tenant NAME` sends a report file to the tenant of an
Alyvix Server, for example from a build pipeline; `alyvix run FILE --server URL --tenant NAME`
does the same with the report of the run, after the run.

- **The token** comes only from the environment variable `ALYVIX_SERVER_TOKEN`: a personal
  access token of the server with the role `uploader` (it can only send reports) or `editor` of
  the tenant. It is never an argument, which other users of the machine could see in the list of
  processes, and no output shows it, also not with `--verbose`.
- **The address** starts with `https://`; `http://` is taken only for this machine
  (`localhost`, `127.0.0.1`, `::1`). The certificate of the server is checked against the
  authorities of the system; `--ca-file FILE` adds the authority of a private server (PEM).
  There is no option that turns the check off. A redirect is not followed, so the token goes
  only to the address that was given.
- **A proxy.** A server that is not this machine is reached through the proxy that the
  environment (`HTTPS_PROXY`, with `NO_PROXY` for the names to reach directly) or the settings
  of the system give for https, when there is one. The proxy only carries the encrypted
  connection: it learns the name of the server, never the token or the report. Its address is
  like `http://proxy.example.com:3128`, with a user name and a password when it asks for them.
- **The file** is sent as a stream, not read whole. A file over 64 MiB, the limit of the server
  for one report, is not sent. The command waits at most 10 seconds for the connection and 120
  seconds for the answer.
- **Every answer** of the server becomes a sentence that says what happened and what to do,
  with the request id of the server, which its administrator finds in its log:

| Answer of the server | What the command says | Exit code of `report push` |
| --- | --- | --- |
| 201 | The run is stored, with its id | 0 |
| 200 | The server has the run already: nothing changed (the same report can be sent again) | 0 |
| 401 | The token is not valid or has expired | 3 |
| 403 | The token does not allow uploads to the tenant | 3 |
| 404 | The address is not the one of an Alyvix Server | 3 |
| 409 `run_exists` | Another tenant has a run with this id | 3 |
| 413 `too_large` | The report is over the limit: record fewer screenshots or artifacts | 3 |
| 422 `report_invalid` | The server cannot use the file, with its reason | 3 |
| 422 `testcase_unknown` | The tenant has no test case with the id of the report: save the test case to the server first, from Studio | 3 |
| A redirect, 5xx, no answer | What happened, and to send the report again later | 3 |

`alyvix run --server` checks the address, the token and `--ca-file` before the run starts, so a
mistake costs no run (exit code 3). After the run, its exit code is the state of the run when
the server has the run, and 3 when it does not: then the standard error says why, that the
report file is kept, and the `alyvix report push` command that sends it later. `--server` and
`--tenant` go together.

```mermaid
sequenceDiagram
    participant U as alyvix report push / alyvix run --server
    participant M as alyvix.cli.upload
    participant S as Alyvix Server
    U->>M: server(address, tenant, ca_file)
    M->>M: https (http for this machine only), ALYVIX_SERVER_TOKEN, authorities of the system and of --ca-file
    M-->>U: Server, or UploadFailed: message, exit code 3 (a run does not start)
    U->>M: push(report file, Server)
    M->>M: size of the file: over 64 MiB is UploadFailed
    M->>S: POST {URL}/alpha/v1/{tenant}/runs, Authorization: Bearer, the file as a stream
    S-->>M: status, {"run_id"} or {"code", "message", "request_id"}, at most 64 KiB read
    alt 201 or 200 with a run id
        M-->>U: message: the run is stored, or was there already
    else any other answer, a redirect, no answer in time
        M-->>U: UploadFailed: what happened and what to do, with the request id
    end
```

*An upload. Everything that can be checked on this machine is checked before a byte is sent;
the answer of the server is untrusted input, read with a bounded size and a checked shape, and
its texts lose the characters that could control the terminal.*
