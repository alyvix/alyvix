// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The bytes of a store: header, frame table, payloads, and the patch list of a delta frame.
//! Every rule of `alyvix/spec/imgstore.md` that can be checked without decoding a picture is checked
//! here.

use std::ops::Range;

use crate::codec::Codec;
use crate::error::{Error, Result};

const MAGIC: &[u8; 4] = b"AXS1";
const FORMAT_VERSION: u16 = 1;
const HEADER_SIZE: usize = 12;
const ENTRY_SIZE: usize = 64;
const PATCH_HEADER_SIZE: usize = 24;
const KIND_KEY: u8 = 0;
const KIND_DELTA: u8 = 1;
const NO_BASE: u32 = u32::MAX;
pub(crate) const MAX_FRAMES: usize = 1_000_000;
pub(crate) const MAX_SIDE: u32 = 65_535;
pub(crate) const MAX_PIXELS: u64 = 100_000_000;
/// The longest chain of delta frames before a key frame.
pub(crate) const MAX_CHAIN: u32 = 16;
/// Side of a tile, in pixels.
pub(crate) const TILE: u32 = 32;

/// One entry of the frame table.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FrameInfo {
    pub codec: Codec,
    /// The frame this one is a delta of. A key frame has none.
    pub base: Option<u32>,
    pub width: u32,
    pub height: u32,
    /// SHA-256 of the rebuilt RGB pixels; zeros for a lossy key frame.
    pub pixels_sha256: [u8; 32],
    /// Where the payload is in the file.
    pub(crate) payload: Range<usize>,
    /// How many delta frames lead from this frame to its key frame.
    pub(crate) chain: u32,
}

/// A rectangle of a picture, in pixels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct Rect {
    pub x: u32,
    pub y: u32,
    pub width: u32,
    pub height: u32,
}

fn u32_at(bytes: &[u8], at: usize) -> u32 {
    u32::from_le_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]])
}

fn u64_at(bytes: &[u8], at: usize) -> Option<usize> {
    let mut field = [0; 8];
    field.copy_from_slice(&bytes[at..at + 8]);
    usize::try_from(u64::from_le_bytes(field)).ok()
}

/// Read the header and the frame table, and check everything they say.
pub(crate) fn read_table(bytes: &[u8]) -> Result<Vec<FrameInfo>> {
    let invalid = Error::InvalidStore;
    if bytes.len() < HEADER_SIZE || &bytes[..4] != MAGIC {
        return Err(invalid("it does not start with the header of a store"));
    }
    if u16::from_le_bytes([bytes[4], bytes[5]]) != FORMAT_VERSION {
        return Err(invalid("its format version is not 1"));
    }
    if bytes[6..8] != [0, 0] {
        return Err(invalid("a reserved field of the header is not zero"));
    }
    let count = u32_at(bytes, 8) as usize;
    let table_end = HEADER_SIZE + count.saturating_mul(ENTRY_SIZE);
    if count > MAX_FRAMES || table_end > bytes.len() {
        return Err(invalid("the frame table is longer than the file"));
    }

    let mut frames: Vec<FrameInfo> = Vec::with_capacity(count);
    let mut payload_start = table_end;
    for entry in bytes[HEADER_SIZE..table_end].chunks_exact(ENTRY_SIZE) {
        let codec = Codec::from_byte(entry[1]).ok_or(invalid("a frame has an unknown codec"))?;
        if entry[2..4] != [0, 0] {
            return Err(invalid("a reserved field of a frame is not zero"));
        }
        let (width, height) = (u32_at(entry, 8), u32_at(entry, 12));
        let sides = 1..=MAX_SIDE;
        if !sides.contains(&width) || !sides.contains(&height) {
            return Err(invalid(
                "a side of a frame is not between 1 and 65 535 pixels",
            ));
        }
        if u64::from(width) * u64::from(height) > MAX_PIXELS {
            return Err(invalid("a frame has more than 100 000 000 pixels"));
        }
        let payload_end = u64_at(entry, 24)
            .filter(|_| u64_at(entry, 16) == Some(payload_start))
            .and_then(|length| payload_start.checked_add(length))
            .filter(|end| *end <= bytes.len())
            .ok_or(invalid(
                "the payloads do not follow each other inside the file",
            ))?;
        let mut pixels_sha256 = [0; 32];
        pixels_sha256.copy_from_slice(&entry[32..64]);
        if !codec.is_lossless() && pixels_sha256 != [0; 32] {
            return Err(invalid("a lossy frame has a pixel hash"));
        }

        let base_index = u32_at(entry, 4);
        let (base, chain) = match entry[0] {
            KIND_KEY if base_index == NO_BASE => (None, 0),
            KIND_KEY => return Err(invalid("a key frame names a base")),
            KIND_DELTA => {
                let base = frames
                    .get(base_index as usize)
                    .ok_or(invalid("the base of a delta frame is not an earlier frame"))?;
                if (base.width, base.height) != (width, height) {
                    return Err(invalid("a delta frame and its base have different sizes"));
                }
                if !codec.is_lossless() || !base.codec.is_lossless() {
                    return Err(invalid("a delta frame or its base is lossy"));
                }
                if base.chain >= MAX_CHAIN {
                    return Err(invalid("a chain has more than 16 delta frames"));
                }
                (Some(base_index), base.chain + 1)
            }
            _ => return Err(invalid("a frame is neither a key frame nor a delta frame")),
        };
        frames.push(FrameInfo {
            codec,
            base,
            width,
            height,
            pixels_sha256,
            payload: payload_start..payload_end,
            chain,
        });
        payload_start = payload_end;
    }
    if payload_start != bytes.len() {
        return Err(invalid("the file is longer than its payloads"));
    }
    Ok(frames)
}

/// What the writer knows about a frame it encoded.
pub(crate) struct Record {
    pub codec: Codec,
    pub base: Option<u32>,
    pub width: u32,
    pub height: u32,
    pub pixels_sha256: [u8; 32],
    pub payload: Vec<u8>,
}

pub(crate) fn write_store(frames: &[Record]) -> Vec<u8> {
    let table_end = HEADER_SIZE + frames.len() * ENTRY_SIZE;
    let payloads: usize = frames.iter().map(|frame| frame.payload.len()).sum();
    let mut out = Vec::with_capacity(table_end + payloads);
    out.extend_from_slice(MAGIC);
    out.extend_from_slice(&FORMAT_VERSION.to_le_bytes());
    out.extend_from_slice(&[0; 2]);
    // The writer never holds more than MAX_FRAMES frames.
    out.extend_from_slice(&(frames.len() as u32).to_le_bytes());
    let mut payload_start = table_end as u64;
    for frame in frames {
        let kind = if frame.base.is_some() {
            KIND_DELTA
        } else {
            KIND_KEY
        };
        out.extend_from_slice(&[kind, frame.codec as u8, 0, 0]);
        out.extend_from_slice(&frame.base.unwrap_or(NO_BASE).to_le_bytes());
        out.extend_from_slice(&frame.width.to_le_bytes());
        out.extend_from_slice(&frame.height.to_le_bytes());
        out.extend_from_slice(&payload_start.to_le_bytes());
        out.extend_from_slice(&(frame.payload.len() as u64).to_le_bytes());
        out.extend_from_slice(&frame.pixels_sha256);
        payload_start += frame.payload.len() as u64;
    }
    for frame in frames {
        out.extend_from_slice(&frame.payload);
    }
    out
}

/// The patches of a delta frame: each rectangle with the place of its image file in the
/// payload. The error is the rule that the list breaks.
pub(crate) fn read_patches(
    payload: &[u8],
    width: u32,
    height: u32,
) -> std::result::Result<Vec<(Rect, Range<usize>)>, &'static str> {
    const TOO_SHORT: &str = "the patch list is longer than the payload";
    if payload.len() < 4 {
        return Err(TOO_SHORT);
    }
    let count = u32_at(payload, 0) as usize;
    let headers_end = count
        .checked_mul(PATCH_HEADER_SIZE)
        .map(|size| size + 4)
        .filter(|end| *end <= payload.len())
        .ok_or(TOO_SHORT)?;

    // One flag for each tile, to see a tile that two patches cover.
    let columns = width.div_ceil(TILE) as usize;
    let mut covered = vec![false; columns * height.div_ceil(TILE) as usize];
    let mut patches = Vec::with_capacity(count);
    let mut data_start = headers_end;
    let mut previous = None;
    for header in payload[4..headers_end].chunks_exact(PATCH_HEADER_SIZE) {
        let rect = Rect {
            x: u32_at(header, 0),
            y: u32_at(header, 4),
            width: u32_at(header, 8),
            height: u32_at(header, 12),
        };
        let right = rect
            .x
            .checked_add(rect.width)
            .filter(|right| *right <= width);
        let bottom = rect
            .y
            .checked_add(rect.height)
            .filter(|bottom| *bottom <= height);
        let (Some(right), Some(bottom)) = (right, bottom) else {
            return Err("a patch is outside the picture");
        };
        let on_grid = rect.x % TILE == 0
            && rect.y % TILE == 0
            && (right % TILE == 0 || right == width)
            && (bottom % TILE == 0 || bottom == height);
        if rect.width == 0 || rect.height == 0 || !on_grid {
            return Err("a patch does not follow the tile grid");
        }
        if previous.is_some_and(|before| before >= (rect.y, rect.x)) {
            return Err("the patches are not sorted");
        }
        previous = Some((rect.y, rect.x));
        for row in rect.y / TILE..bottom.div_ceil(TILE) {
            for column in rect.x / TILE..right.div_ceil(TILE) {
                let tile = &mut covered[row as usize * columns + column as usize];
                if std::mem::replace(tile, true) {
                    return Err("two patches overlap");
                }
            }
        }
        let data_end = u64_at(header, 16)
            .and_then(|length| data_start.checked_add(length))
            .filter(|end| *end <= payload.len())
            .ok_or(TOO_SHORT)?;
        patches.push((rect, data_start..data_end));
        data_start = data_end;
    }
    if data_start != payload.len() {
        return Err("the payload is longer than its patches");
    }
    Ok(patches)
}

/// The payload of a delta frame from its patches, which are sorted and do not overlap.
pub(crate) fn write_patches(patches: &[(Rect, Vec<u8>)]) -> Vec<u8> {
    let mut out = Vec::new();
    out.extend_from_slice(&(patches.len() as u32).to_le_bytes());
    for (rect, data) in patches {
        for field in [rect.x, rect.y, rect.width, rect.height] {
            out.extend_from_slice(&field.to_le_bytes());
        }
        out.extend_from_slice(&(data.len() as u64).to_le_bytes());
    }
    for (_, data) in patches {
        out.extend_from_slice(data);
    }
    out
}
