# Screenshot store (`.axs`)

A screenshot store holds a sequence of pictures of the same page in little space. Most pictures of
a run differ from the previous one only in a small area, so a picture is stored either whole (a
**key frame**) or as the parts that changed against another picture of the store (a **delta
frame**). Every picture is rebuilt exactly: the store never loses a pixel, unless a lossy key frame
was asked for explicitly.

This document fixes the bytes. The codec is the crate `alyvix-imgstore`; there is no second
implementation.

## Terms

- **Pixels** of a frame: `width × height × 3` bytes, rows from top to bottom, pixels from left to
  right, three bytes for each pixel in the order red, green, blue. There is no alpha.
- **Pixel hash**: the SHA-256 of the pixels of a frame.
- **Tile**: a square of 32 × 32 pixels of the grid that starts at the top left corner. Tiles of the
  last column and of the last row are smaller when the size is not a multiple of 32.
- All whole numbers are unsigned and **little-endian**.

## File layout

```mermaid
flowchart TB
    subgraph file ["A .axs file"]
        H["Header: 12 bytes"]
        T["Frame table: 64 bytes for each frame"]
        P0["Payload of frame 0"]
        P1["Payload of frame 1"]
        PN["..."]
    end
    H -->|"frame count N"| T
    T -->|"offset and length of each payload"| P0
    T --> P1
    P1 -.->|"a delta frame names its base in the table"| P0
```

_The three parts of a store. The table has one fixed-size entry for each frame, so any frame can be
found without reading the others; a delta frame is rebuilt from its base, which is always an
earlier frame._

### Header (12 bytes)

| Offset | Size | Field | Value |
| --- | --- | --- | --- |
| 0 | 4 | magic | `41 58 53 31` (`AXS1`) |
| 4 | 2 | `format_version` | 1 |
| 6 | 2 | reserved | 0 |
| 8 | 4 | `frame_count` | N, from 0 to 1 000 000 |

### Frame table (N entries of 64 bytes)

Entry `i` starts at offset `12 + 64 × i`.

| Offset in entry | Size | Field | Value |
| --- | --- | --- | --- |
| 0 | 1 | `kind` | 0 = key frame, 1 = delta frame |
| 1 | 1 | `codec` | 0 = WebP lossless, 1 = PNG, 2 = WebP lossy |
| 2 | 2 | reserved | 0 |
| 4 | 4 | `base_index` | key frame: `FF FF FF FF`; delta frame: index of its base |
| 8 | 4 | `width` | 1 to 65 535 |
| 12 | 4 | `height` | 1 to 65 535 |
| 16 | 8 | `payload_offset` | from the start of the file |
| 24 | 8 | `payload_length` | in bytes |
| 32 | 32 | `pixels_sha256` | pixel hash of the rebuilt frame |

### Payloads

The payloads follow the table in frame order, with no gap: the payload of frame 0 starts at
`12 + 64 × N`, and each next one starts where the previous one ends. The file ends with the last
payload.

**Key frame.** The payload is one complete image file in the codec of the frame (a WebP file or a
PNG file) of exactly `width × height` pixels.

**Delta frame.** The payload is a list of patches. A patch is a rectangle of the picture that
replaces the same rectangle of the base.

| Offset in payload | Size | Field |
| --- | --- | --- |
| 0 | 4 | `patch_count` P (0 is allowed: the picture is equal to its base) |
| 4 | 24 × P | patch headers |
| 4 + 24 × P | | patch data, in the order of the headers, with no gap |

Patch header (24 bytes):

| Offset | Size | Field |
| --- | --- | --- |
| 0 | 4 | `x` |
| 4 | 4 | `y` |
| 8 | 4 | `width` |
| 12 | 4 | `height` |
| 16 | 8 | `data_length` |

The data of a patch is one complete image file in the codec of the frame, of exactly the width and
height of the patch.

## Rules a store must follow

A reader refuses a store that breaks any of these rules, with an error that names the rule. It
never tries to repair.

1. The magic and the version are as above; reserved fields are 0; the sizes add up to the length of
   the file exactly.
2. `width × height` of a frame is at most 100 000 000 pixels.
3. The base of a delta frame has a lower index and the same width and height.
4. The chain from a delta frame to its key frame has at most 16 delta frames.
5. A delta frame is lossless: its codec is 0 or 1. Its base, and every frame of its chain, is
   lossless too.
6. Patches lie inside the picture, start on the tile grid (`x` and `y` are multiples of 32), end on
   the tile grid or at the edge of the picture, do not overlap, and are sorted by `y`, then by `x`.
7. An image file inside a payload decodes to pixels without alpha, of the stated size. A WebP file
   is a still picture, not an animation.
8. For a lossless frame (codec 0 or 1), the pixel hash of the rebuilt picture is equal to
   `pixels_sha256`. This is checked every time a frame is rebuilt.
9. For a lossy key frame (codec 2), `pixels_sha256` is 32 zero bytes and nothing is checked: two
   decoders can give slightly different pixels for the same lossy file.

## Rebuilding a frame

```mermaid
flowchart TD
    START["Rebuild frame i"] --> KIND{"kind of frame i"}
    KIND -->|"key frame"| DEC["Decode the image file of the payload"]
    KIND -->|"delta frame"| BASE["Rebuild its base frame (same steps)"]
    BASE --> COPY["Copy the pixels of the base"]
    COPY --> PATCH["Decode each patch and write it at x, y"]
    DEC --> CHECK{"lossless?"}
    PATCH --> CHECK
    CHECK -->|"yes"| HASH["Compare the pixel hash with pixels_sha256"]
    CHECK -->|"no"| DONE["Pixels of frame i"]
    HASH -->|"equal"| DONE
    HASH -->|"different"| FAIL["Error: the store is damaged"]
```

_How a reader gets the pixels of one frame. A reader that rebuilds many frames keeps the last
rebuilt ones in memory, so a chain is not decoded again for each frame._

A program that keeps the frames apart from their file (the Alyvix server stores each frame as a
row of its database) rebuilds a picture in the same way from the frames of its chain: the key
frame first, then each delta frame on top of the one before it. The crate has `rebuild_chain`
for this; it checks the same rules of size, codec and chain length as for a file, and the same
pixel hashes.

## How the writer chooses

These choices change the size of a store, never the pixels that come out of it. A reader does not
depend on them.

- A picture becomes a **key frame** when the store is empty, when its size differs from the
  previous picture, when more than 45 % of its tiles differ from the previous picture, or when the
  previous picture already has a chain of 16 delta frames. In every other case it becomes a delta
  frame whose base is the previous picture.
- A tile is **changed** when at least one of its bytes differs. The comparison is exact, with no
  tolerance.
- Changed tiles become patches in this way: in each row of tiles, neighbouring changed tiles are
  joined into runs; a run is then joined with the run of the next rows as long as it starts and
  ends in the same columns.
- The codec is WebP lossless. PNG is used when the caller asks for it, and always when a side is
  longer than 16 383 pixels, which WebP cannot store.
- WebP files are written by libwebp with its default effort. For screenshots its lossless files
  are about four times smaller than PNG files, while the lossless files of the encoder of the
  `image-webp` crate are larger than PNG files. WebP files are read by `image-webp`, which is
  written in Rust without unsafe code: the bytes of a store are not trusted, the pixels given to
  the writer are.
- A lossy key frame is written only when the caller asks for it, and only for the screenshots of a
  run. Definition screenshots and the templates of vision nodes are always lossless. A picture that
  follows a lossy key frame is a key frame too.
- After writing, the writer rebuilds every frame from the bytes it produced and compares the
  pixels with the pictures it was given.

## Examples

[`fixtures/imgstore/two_frames.axs`](fixtures/imgstore/two_frames.axs) is a store of two pictures
of 64 × 32 pixels (two tiles), written with the PNG codec. Its PNG files hold their pixels without
compression, so the same bytes can be built anywhere without an image library.

- Frame 0 is a key frame: the left tile is red (`FF 00 00`), the right tile is blue (`00 00 FF`).
- Frame 1 is a delta frame on frame 0 with one patch at `x = 32`, `y = 0`, 32 × 32, all green
  (`00 FF 00`). Rebuilt, its left tile is red and its right tile is green.

[`fixtures/imgstore/empty.axs`](fixtures/imgstore/empty.axs) is a store with no frame: the 12 bytes
of the header.

The test `tests/test_spec_imgstore.py` builds both files again from this description and compares
them byte for byte with the fixtures, then reads the table back and checks the pixel hashes.

[`fixtures/imgstore/session.axs`](fixtures/imgstore/session.axs) is a store of 50 screenshots of
1280 × 800 pixels, taken in Chromium after each action of a session on a small monitoring portal:
sign in, filter, sort and page a list, open a side panel and a dialog, read a chart, change a
setting, sign out. 15 pictures are key frames and 35 are delta frames.

| The 50 pictures as | Bytes |
| --- | --- |
| PNG files written by the browser | 2 520 189 |
| One store, WebP lossless | 429 856 |

The store is 5.9 times smaller. A test of the crate packs the pictures again and fails when the
store is not at least five times smaller than the same pictures as PNG files.

The page and the script that takes the pictures are in
[`fixtures/imgstore/session/`](fixtures/imgstore/session/). To make the fixture again:

```sh
python alyvix/spec/fixtures/imgstore/session/record.py <folder>
cargo run --release --manifest-path native/Cargo.toml -p alyvix-imgstore --example pack -- <folder> alyvix/spec/fixtures/imgstore/session.axs
```

Another version of the browser, or other fonts, draw other pixels, and another version of libwebp
can write other bytes for the same pixels. So this fixture is replaced, never compared byte for
byte; what must stay true is that it is read and that every picture has its pixel hash.
