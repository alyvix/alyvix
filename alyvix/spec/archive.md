# The Alyvix archive

A test case and a report are files with the extension `.alyvix`. Each is a ZIP archive. This
document says which ZIP files are Alyvix archives, how they are written, and how the two hashes
of a test case are computed. The schemas in `schemas/` describe the JSON files inside.

The crate `alyvix-format` (`native/crates/alyvix-format`) is the only reader and writer. The
runtime uses it through the native module, the server links it. Other programs get the content
from one of them and do not open archives themselves.

## Telling the files apart

| First bytes of the file | What it is |
| --- | --- |
| `{`, after optional white space or a UTF-8 byte order mark | A test case of Alyvix 3 (one JSON document). It is refused with a message that names it |
| `PK\x03\x04`, then a first entry `mimetype` that is not compressed | An Alyvix archive. The content of the entry says which kind |
| Anything else | Not an Alyvix file |

| Content of `mimetype` | Kind |
| --- | --- |
| `application/vnd.alyvix.testcase+zip` | Test case |
| `application/vnd.alyvix.report+zip` | Report |

The media type is written without a line end. Because the entry is the first one and is not
compressed, its name starts at byte 30 of the file and its content at byte 38: the kind can be
read from the first 100 bytes without a ZIP library.

## Entries

The list is closed. An entry with any other name is refused, so no name can point outside the
folder an archive is unpacked into.

**Test case**

| Entry | Required | Content |
| --- | --- | --- |
| `mimetype` | yes | The media type |
| `manifest.json` | yes | Format version, identifier, hashes, required capabilities |
| `testcase.json` | yes | The logic |
| `layout.json` | no | Positions for the editor |
| `requirements.txt` | no | Python packages of the code nodes |
| `code/<name>.py` | no | Source of a code node |
| `code/lib/<name>.py` | no | Modules shared by the code nodes |
| `code/pytest.ini` | no | Settings of pytest for the test files of the code nodes: markers, `addopts`. A text in UTF-8, like every entry under `code/` |
| `assets/screenshots/index.json` | no | Which screenshot belongs to which node |
| `assets/screenshots/<name>.axs` | no | Screenshot stores, see `imgstore.md` |
| `assets/templates/<name>.png` | no | Templates of the vision nodes: the box of an image component, cut without loss from the definition screenshot of its node when the test case is saved through a session (`session-protocol.md`, "Templates") |
| `assets/files/<name>` | no | Files used by upload nodes |

**Report**

| Entry | Required | Content |
| --- | --- | --- |
| `mimetype` | yes | The media type |
| `manifest.json` | yes | Format version, run identifier, identifier and hashes of the test case |
| `run.json` | yes | The run. Its member `videos` names the videos under `artifacts/` and says when each began (`start_us`: microseconds from the start of the run, on the clock of the machine). It is the time of the first picture of the video. Chromium stamps each picture with the moment it was taken, and that is the time. Firefox takes pictures before a run can watch them and WebKit can stamp them some tenths of a second late, so for them the time is worked out from the end of the video: a page that is about to close takes three last pictures, the file ends a known time after the third, and its length says when the first one was. When that cannot be done (a page that closed by itself or took long to close, a file without its length), the time is the one at which the first picture was seen. A browser takes the first picture of a page some tenths of a second after the page opened, and Chromium takes none of a page that stands still until it is asked to draw the page again: after each node a run asks that and waits for the picture, for one second and a half at most and in no measure, so that a video has its page as it was before the first thing the test case did to it. A video has 25 pictures a second, and a recorder gives each picture the place nearest to its time: a picture can be in the video up to 20 ms before it was taken. A reader that shows a moment `t` (seconds from `start_us`) therefore shows the picture number `floor(t * 25 - 0.5)`, not below 0, which is the last one that was surely taken by then; the middle of its stay, `(number + 0.5) / 25` seconds, is the place to seek to. So a video never shows what had not happened yet, and can be up to 40 ms behind |
| `spans.jsonl` | yes | One line for each span |
| `flow.jsonl` | no | One line for each node that the flow reached, measured or not, in the order they began: what a replay of the run on the graph follows. A report without it is replayed from its spans, so only through the measured nodes. `start_offset_us` of a line is on the clock of the run, which stands still while the browser starts and while a screenshot is taken; `unmeasured_us` is for how long it had stood still when the node began, so the two together are the start of the node on the clock of the machine, where a video of the run is found |
| `values.jsonl`, `log.jsonl` | no | Values and log lines |
| `testcase/<entry>` | `manifest.json` and `testcase.json` | Every entry of the test case that ran, except its `mimetype` |
| `screenshots/run.axs` | no | Screenshots of the run |
| `artifacts/video.webm`, `artifacts/network.har`, `artifacts/diagnostic.zip` | no | Optional artifacts. The network log and the diagnostic trace are one file each for the whole run: when code of the test case made contexts of its own (a script that starts the browser library itself, a test file for pytest), their logs are joined into `network.har`, and their traces into `diagnostic.zip` the way the test runner of the browser library joins traces, with the number of each trace in front of the names of its parts (`0-trace.trace`, `1-trace.network`), so that the trace viewer of the library opens the file |
| `artifacts/video-<n>.webm` | no | The video of the page whose video began as number `n` of the run, from 2 to 99 (`video.webm` is the first one). The pages of the browser of the run and the pages of the browsers that code of the test case started itself are counted together |

`<name>` is one file name that is valid on Windows, Linux and macOS:

- 1 to 255 bytes of UTF-8;
- none of `/ \ : * ? " < > |` and no control character;
- no space at the start, no space or dot at the end;
- not a device name of Windows (`con`, `prn`, `aux`, `nul`, `com0` to `com9`, `lpt0` to `lpt9`),
  with or without an extension, in any case of the letters.

Two names that differ only in the case of their letters are refused: they would be one file on
Windows and macOS.

## What the reader refuses

```mermaid
flowchart TB
    FILE["Bytes of a file"]
    DETECT["detect: first bytes"]
    ZIP["container: ZIP structure"]
    UNPACK["container: unpack every entry"]
    FIRST["First entry is the stored mimetype"]
    MANIFEST["Manifests: format version"]
    NAMES["Entry names and required entries"]
    OK["Archive in memory"]
    VERIFY["verify: hashes of the manifest"]
    FILE -->|"at most the size limit"| DETECT
    DETECT -->|"Alyvix media type found"| ZIP
    ZIP -->|"entries listed once, no shared bytes, sizes under the limits"| UNPACK
    UNPACK -->|"declared size and checksum hold"| FIRST
    FIRST -->|"kind of the archive"| MANIFEST
    MANIFEST -->|"format is not newer than the reader"| NAMES
    NAMES -->|"only known names, nothing missing"| OK
    OK -.->|"when the caller asks"| VERIFY
```

_The steps of `Archive::read`, in order. Each arrow says what must be true to go on; anything
else ends with an error that names the reason. Nothing is written to a disk at any step._

The reader takes only the part of ZIP that the writer produces, plus what common ZIP programs
add without changing the meaning (an archive comment, extra fields, data descriptors).

| Refused | Why |
| --- | --- |
| A file over the size limit, more entries than the limit, an entry or a total unpacked size over the limits | The limits are checked on the sizes the archive declares, before anything is unpacked |
| An entry that unpacks to a size other than the declared one, or with a wrong CRC-32 | A declared size is only a claim: unpacking stops one byte after it |
| Two entries that share bytes of the file | This is how a small file unpacks to a very large one |
| A name that is listed twice, also with letters in another case | Two programs could read two different contents |
| A local header that does not name the entry the central directory names | The same reason |
| A name that is not in the tables above | Path traversal, absolute paths, unknown folders |
| A name that is not UTF-8, or not ASCII without the UTF-8 flag | Old code pages are read differently by each program |
| Symbolic links, folders, devices and other special files | Only regular files exist in an archive |
| Encrypted entries, compression other than "stored" and "deflate", ZIP64, several disks | Not needed by the format |
| A first entry that is not the stored `mimetype` with exactly one of the two media types | The kind of the file must be readable from its first bytes |
| A `format` in a manifest that is higher than the reader's | The message names the format found and the newest one the program reads. It comes before any complaint about names, because a newer format may add entries |
| A manifest that does not follow its schema, a missing required entry | |

Default limits: 256 MiB for the file, 4 096 entries, 256 MiB for one entry, 512 MiB for all
entries together. A caller can set lower ones.

The reader does not check the JSON files other than the manifests against their schemas, and it
does not compare the hashes of the manifest with the content. The second is a separate call
(`Archive::verify`), because a caller may want to open a file whose manifest is out of date in
order to repair it.

## Writing

The same content always gives the same bytes.

- Order of the entries: `mimetype`, `manifest.json`, then all the others sorted by the bytes of
  their names.
- `mimetype` and the entries that are compressed already (`.axs`, `.png`, `.webm`, `.zip`) are
  stored. Every other entry is compressed with "deflate", level 6.
- Every entry has the date 1 January 1980, 00:00, no extra field, no comment, no file
  permissions, and the flag that says its name is UTF-8.
- No ZIP64: an archive holds fewer than 65 535 entries and less than 4 GiB.
- A writer refuses to write an archive that its reader would refuse.

The bytes are the same for one version of the writer. A new version of the compression library
may compress differently; the test on the files of `fixtures/archives/` then fails and the
change is reviewed. The hashes below never depend on the compressed bytes.

## The two hashes

`manifest.json` of a test case holds two SHA-256 values.

| Hash | Covers | Used for |
| --- | --- | --- |
| `logic_sha256` | `testcase.json`, `requirements.txt`, `code/`, `assets/templates/`, `assets/files/` | "Is this the definition that the run was made with?" |
| `content_sha256` | The same, plus `layout.json` and `assets/screenshots/` | The identity of a revision |

`mimetype` and `manifest.json` are not covered. In a report, the hashes are those of the test
case under `testcase/`, with the paths written without that prefix; the manifest of the report
and the manifest under `testcase/` hold the same identifier and the same hashes.

**How a hash is computed**

1. Take the covered entries in the order of the bytes of their paths.
2. For each one compute the SHA-256 of its canonical form (below).
3. Write one line for each entry: the 64 lowercase hexadecimal digits, two spaces, the path, a
   line feed. This is the output of the `sha256sum` program for the canonical files.
4. The hash is the SHA-256 of those lines.

```text
234a5eea2d2fc994fd188692d2a481b388fb97ae68cce24990db5d6785f219a0  assets/screenshots/definition.axs
3b9515fb264c8052249add2bcbe1ff29478ddbd2f95b2f8ca6afaa944660a0b8  assets/screenshots/index.json
a461540368e546c7082d358e40412ceffd88533f0cb87f1076d61a98212425b3  layout.json
ede1f4df4e20e012142a0292d6e41b86d5d9144556d5e6b9c42bb3ecfbba68ce  testcase.json
```

_The lines behind the `content_sha256` of the fixture `portal_login`. Their SHA-256 is the value
in its manifest, `04e00939...37ec`. The `logic_sha256` of the same fixture is the SHA-256 of the
last line alone._

**Canonical form**

| Entry | Canonical form |
| --- | --- |
| `testcase.json`, `layout.json`, `assets/screenshots/index.json` | The JSON document written as RFC 8785 says (JSON Canonicalization Scheme): no white space, members sorted by name as UTF-16 code units, numbers as ECMAScript writes them, strings with the shortest escapes |
| `requirements.txt`, everything under `code/` | The text as UTF-8 without a byte order mark, with every `CR LF` and every single `CR` replaced by `LF` |
| Every other covered entry | Its bytes as they are |

**`requirements.txt`.** Each line names one package of the package index with one exact
version, `name==1.2.3`, and each package once. An empty line and a comment (`#` to the end
of the line) ask for nothing. Nothing else is allowed: no option, no address, no folder, no
range of versions, no extra, no marker. A file with another line is not refused as an
archive: it is a problem of the test case (`requirements_invalid`), which then does not run.

So the formatting of a JSON file, the order of its members and the line ends of a Python file do
not change a hash, while a file under `assets/files/` is hashed exactly as it is, also when it is
JSON or text.

A JSON entry that is not valid JSON, a text entry that is not valid UTF-8, and a JSON number
that a double cannot hold are errors: the archive has no hashes. If a member name is repeated in
a JSON object, the last one counts.

## Fixtures

`fixtures/archives/` holds the archive file of each fixture folder, written by the crate:

| Archive | Content |
| --- | --- |
| `minimal.alyvix` | `fixtures/testcases/minimal/` |
| `portal_login.alyvix` | `fixtures/testcases/portal_login/` |
| `portal_login_timeout.report.alyvix` | `fixtures/reports/portal_login_timeout/` |

The tests of the crate check that each folder has the true hashes in its manifest, that writing
it gives exactly the file kept here, and that reading that file and writing it again gives the
same bytes. After a wanted change of a fixture:

```sh
ALYVIX_UPDATE_FIXTURES=1 cargo test --manifest-path native/Cargo.toml -p alyvix-format
```

This writes the manifests and the archive files again. Then write `fixtures/golden.json` again
([README.md](README.md), "Fixtures"), which holds the hashes and the entries of the archives.
Look at the difference before committing.

## Not covered

- Names that differ only in their Unicode normalisation are not seen as the same name.
- An archive is read into memory as a whole. The limits bound the memory; entries are not given
  as streams.
- The reader was not tried with a fuzzer. A test cuts a valid archive at every length and
  changes every byte of it, and checks that the reader returns an error or an archive.
