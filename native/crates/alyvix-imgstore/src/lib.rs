// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! Codec of the screenshot store (`.axs`): exact key frames and delta frames.
//!
//! The byte layout and the rules are in `alyvix/spec/imgstore.md`. [`StoreWriter`] takes pictures one
//! after the other and stores each as a whole picture or as the parts that changed;
//! [`Store`] reads a file and rebuilds any picture exactly. [`rebuild_chain`] does the same for
//! frames that are kept apart from their file, as the rows of a database, and
//! [`StoreWriter::push_frame`] puts such frames back into a store as they are.
//!
//! The crate does no file access: it works on bytes in memory. It is also used by the Alyvix
//! server, so it has no Python dependency.

#![forbid(unsafe_code)]

mod codec;
mod delta;
mod error;
mod layout;
#[cfg(test)]
mod tests;

use sha2::{Digest as _, Sha256};

pub use codec::Codec;
use codec::WEBP_MAX_SIDE;
pub use error::{Error, Result};
pub use layout::FrameInfo;
use layout::{MAX_CHAIN, MAX_FRAMES, MAX_PIXELS, MAX_SIDE, Record};

/// A picture as RGB pixels: three bytes for each pixel, rows from top to bottom.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Picture {
    width: u32,
    height: u32,
    pixels: Vec<u8>,
}

impl Picture {
    /// `pixels` holds `width x height x 3` bytes.
    pub fn new(width: u32, height: u32, pixels: Vec<u8>) -> Result<Self> {
        Self::check_size(width, height)?;
        if pixels.len() as u64 != u64::from(width) * u64::from(height) * 3 {
            return Err(Error::InvalidPicture(
                "the pixel data does not match the size",
            ));
        }
        Ok(Self {
            width,
            height,
            pixels,
        })
    }

    /// A picture from a PNG file of any colour type and bit depth, such as a screenshot of a
    /// browser. The alpha channel is dropped.
    pub fn from_png(file: &[u8]) -> Result<Self> {
        codec::decode_png(file)
    }

    fn check_size(width: u32, height: u32) -> Result<()> {
        let sides = 1..=MAX_SIDE;
        if !sides.contains(&width) || !sides.contains(&height) {
            return Err(Error::InvalidPicture(
                "a side is not between 1 and 65 535 pixels",
            ));
        }
        if u64::from(width) * u64::from(height) > MAX_PIXELS {
            return Err(Error::InvalidPicture("it has more than 100 000 000 pixels"));
        }
        Ok(())
    }

    pub fn width(&self) -> u32 {
        self.width
    }

    pub fn height(&self) -> u32 {
        self.height
    }

    pub fn pixels(&self) -> &[u8] {
        &self.pixels
    }

    pub fn into_pixels(self) -> Vec<u8> {
        self.pixels
    }

    /// The picture as one exact image file, as a key frame holds it. `codec` is a lossless
    /// one, and WebP only for a picture with no side over 16 383 pixels.
    pub fn to_file(&self, codec: Codec) -> Result<Vec<u8>> {
        if !codec.is_lossless() {
            return Err(Error::InvalidPicture(
                "an exact image file needs a lossless codec",
            ));
        }
        if codec == Codec::WebpLossless && self.width.max(self.height) > WEBP_MAX_SIDE {
            return Err(Error::InvalidPicture(
                "a WebP file has no side over 16 383 pixels",
            ));
        }
        codec::encode(codec, self.width, self.height, &self.pixels, 0)
    }
}

fn pixel_hash(pixels: &[u8]) -> [u8; 32] {
    Sha256::digest(pixels).into()
}

/// The picture that the next one is compared with.
struct Previous {
    picture: Picture,
    /// Delta frames between it and its key frame.
    chain: u32,
    lossless: bool,
}

/// Builds a store from pictures given one after the other.
///
/// Every picture is decoded again from the bytes just produced and compared with the picture
/// given, so a store that comes out of [`Self::finish`] rebuilds exactly. A frame that was
/// encoded before ([`Self::push_frame`]) is taken as it is.
pub struct StoreWriter {
    use_png: bool,
    frames: Vec<Record>,
    previous: Option<Previous>,
}

impl StoreWriter {
    /// A writer for the given lossless codec: [`Codec::WebpLossless`] is the usual one.
    /// A picture with a side over 16 383 pixels is stored as PNG in any case.
    pub fn new(codec: Codec) -> Result<Self> {
        if !codec.is_lossless() {
            return Err(Error::InvalidPicture(
                "a store is lossless; a lossy picture is added with push_lossy",
            ));
        }
        Ok(Self {
            use_png: codec == Codec::Png,
            frames: Vec::new(),
            previous: None,
        })
    }

    /// Add a picture, stored exactly. Returns the index of its frame.
    pub fn push(&mut self, picture: &Picture) -> Result<usize> {
        self.check_room()?;
        let (width, height) = (picture.width, picture.height);
        let codec = if self.use_png || width.max(height) > WEBP_MAX_SIDE {
            Codec::Png
        } else {
            Codec::WebpLossless
        };
        let base = self.previous.as_ref().filter(|previous| {
            previous.lossless
                && previous.chain < MAX_CHAIN
                && (previous.picture.width, previous.picture.height) == (width, height)
        });
        let changed = base.and_then(|base| {
            delta::changed_rects(width, height, &base.picture.pixels, &picture.pixels)
        });

        let (payload, chain) = match (base, changed) {
            (Some(base), Some(rects)) => {
                let mut rebuilt = base.picture.pixels.clone();
                let mut patches = Vec::with_capacity(rects.len());
                for rect in rects {
                    let file = codec::encode(
                        codec,
                        rect.width,
                        rect.height,
                        &delta::crop(width, &picture.pixels, rect),
                        0,
                    )?;
                    let decoded = codec::decode(codec, rect.width, rect.height, &file)
                        .map_err(|_| Error::SelfCheckFailed)?;
                    delta::paste(width, &mut rebuilt, rect, &decoded);
                    patches.push((rect, file));
                }
                if rebuilt != picture.pixels {
                    return Err(Error::SelfCheckFailed);
                }
                (layout::write_patches(&patches), base.chain + 1)
            }
            _ => {
                let file = codec::encode(codec, width, height, &picture.pixels, 0)?;
                let decoded = codec::decode(codec, width, height, &file)
                    .map_err(|_| Error::SelfCheckFailed)?;
                if decoded != picture.pixels {
                    return Err(Error::SelfCheckFailed);
                }
                (file, 0)
            }
        };
        // The base of a delta frame is always the frame before it.
        let previous_index = self.frames.len().saturating_sub(1) as u32;
        self.frames.push(Record {
            codec,
            base: (chain > 0).then_some(previous_index),
            width,
            height,
            pixels_sha256: pixel_hash(&picture.pixels),
            payload,
        });
        self.previous = Some(Previous {
            picture: picture.clone(),
            chain,
            lossless: true,
        });
        Ok(self.frames.len() - 1)
    }

    /// Add a picture as a lossy key frame: smaller, and not exact. Only for the screenshots of
    /// a run, never for a definition screenshot. `quality` goes from 0 to 100.
    pub fn push_lossy(&mut self, picture: &Picture, quality: u8) -> Result<usize> {
        self.check_room()?;
        if picture.width.max(picture.height) > WEBP_MAX_SIDE {
            return Err(Error::InvalidPicture(
                "a lossy picture has no side over 16 383 pixels",
            ));
        }
        if quality > 100 {
            return Err(Error::InvalidPicture("the quality goes from 0 to 100"));
        }
        let payload = codec::encode(
            Codec::WebpLossy,
            picture.width,
            picture.height,
            &picture.pixels,
            quality,
        )?;
        codec::decode(Codec::WebpLossy, picture.width, picture.height, &payload)
            .map_err(|_| Error::SelfCheckFailed)?;
        self.frames.push(Record {
            codec: Codec::WebpLossy,
            base: None,
            width: picture.width,
            height: picture.height,
            pixels_sha256: [0; 32],
            payload,
        });
        // The next picture cannot be a delta of pixels that are not exact.
        self.previous = Some(Previous {
            picture: picture.clone(),
            chain: 0,
            lossless: false,
        });
        Ok(self.frames.len() - 1)
    }

    /// Add a frame that is encoded already, as a database gives it that keeps every frame in a
    /// row of its own ([`Frame`]): a key frame, or with `on_previous` a delta frame of the frame
    /// added just before it. Returns the index of the frame.
    ///
    /// Nothing is decoded, so this costs a copy where [`Self::push`] costs an encoding.
    /// [`Self::finish`] checks the rules of the frame table; the pixels are checked against
    /// the hash of the frame by who rebuilds its picture, as for any store that is read.
    pub fn push_frame(&mut self, frame: &Frame<'_>, on_previous: bool) -> Result<usize> {
        self.check_room()?;
        let base = match (on_previous, self.frames.len().checked_sub(1)) {
            (false, _) => None,
            (true, Some(previous)) => Some(previous as u32),
            (true, None) => {
                return Err(Error::InvalidStore("a delta frame has no frame before it"));
            }
        };
        self.frames.push(Record {
            codec: frame.codec,
            base,
            width: frame.width,
            height: frame.height,
            // A lossy frame has no pixel hash in a store.
            pixels_sha256: if frame.codec.is_lossless() {
                frame.pixels_sha256
            } else {
                [0; 32]
            },
            payload: frame.payload.to_vec(),
        });
        // The pixels of this frame are not known here: the next picture is a key frame.
        self.previous = None;
        Ok(self.frames.len() - 1)
    }

    /// How many pictures were added.
    pub fn len(&self) -> usize {
        self.frames.len()
    }

    pub fn is_empty(&self) -> bool {
        self.frames.is_empty()
    }

    /// The bytes of the store.
    pub fn finish(self) -> Result<Vec<u8>> {
        let bytes = layout::write_store(&self.frames);
        // The pictures were checked one by one; this checks the table that joins them.
        Store::open(&bytes)?;
        Ok(bytes)
    }

    fn check_room(&self) -> Result<()> {
        if self.frames.len() >= MAX_FRAMES {
            return Err(Error::InvalidPicture(
                "a store holds at most 1 000 000 pictures",
            ));
        }
        Ok(())
    }
}

/// A store that was read and whose table follows the rules. The pictures are decoded only
/// when they are asked for.
#[derive(Debug, Clone)]
pub struct Store<'a> {
    bytes: &'a [u8],
    frames: Vec<FrameInfo>,
}

impl<'a> Store<'a> {
    /// Check the header and the frame table. The bytes are not trusted.
    pub fn open(bytes: &'a [u8]) -> Result<Self> {
        Ok(Self {
            bytes,
            frames: layout::read_table(bytes)?,
        })
    }

    /// The frames, in the order they were stored.
    pub fn frames(&self) -> &[FrameInfo] {
        &self.frames
    }

    /// The payload of a frame as it is in the file.
    pub fn payload(&self, index: usize) -> Result<&'a [u8]> {
        let frame = self.frames.get(index).ok_or(Error::NoSuchFrame(index))?;
        Ok(&self.bytes[frame.payload.clone()])
    }

    /// Rebuild one picture. For a lossless frame the pixels are checked against the hash of
    /// the table, so what comes back is exactly what was stored.
    pub fn rebuild(&self, index: usize) -> Result<Picture> {
        self.rebuild_from(index, None)
    }

    /// Rebuild every picture in order. Each one is kept until the next is done, so a chain of
    /// delta frames is decoded once.
    pub fn pictures(&self) -> impl Iterator<Item = Result<Picture>> + '_ {
        let mut previous: Option<(usize, Picture)> = None;
        (0..self.frames.len()).map(move |index| {
            let picture = self.rebuild_from(index, previous.as_ref())?;
            previous = Some((index, picture.clone()));
            Ok(picture)
        })
    }

    /// `known` is a frame that was rebuilt already.
    fn rebuild_from(&self, index: usize, known: Option<&(usize, Picture)>) -> Result<Picture> {
        let frame = self.frames.get(index).ok_or(Error::NoSuchFrame(index))?;
        let payload = &self.bytes[frame.payload.clone()];
        // The table was checked: a chain is at most 16 frames long.
        let base = match (frame.base, known) {
            (None, _) => None,
            (Some(base), Some((known_index, picture))) if *known_index == base as usize => {
                Some(picture.pixels.clone())
            }
            (Some(base), _) => Some(self.rebuild_from(base as usize, known)?.pixels),
        };
        let frame = Frame {
            codec: frame.codec,
            width: frame.width,
            height: frame.height,
            pixels_sha256: frame.pixels_sha256,
            payload,
        };
        Ok(Picture {
            width: frame.width,
            height: frame.height,
            pixels: frame.pixels(index, base)?,
        })
    }
}

/// A frame outside a store: what the frame table says of it, and its payload. A database that
/// keeps every frame in a row of its own rebuilds a picture with [`rebuild_chain`].
#[derive(Debug, Clone, Copy)]
pub struct Frame<'a> {
    pub codec: Codec,
    pub width: u32,
    pub height: u32,
    /// SHA-256 of the rebuilt RGB pixels; not looked at for a lossy key frame.
    pub pixels_sha256: [u8; 32],
    pub payload: &'a [u8],
}

impl Frame<'_> {
    /// The pixels of the frame. `base` holds the pixels of the frame that a delta frame
    /// changes; a key frame has none. `index` is the number of the frame in an error.
    fn pixels(&self, index: usize, base: Option<Vec<u8>>) -> Result<Vec<u8>> {
        let damaged = |reason: String| Error::DamagedFrame {
            frame: index,
            reason,
        };
        let (width, height) = (self.width, self.height);
        let pixels = match base {
            None => codec::decode(self.codec, width, height, self.payload).map_err(damaged)?,
            Some(mut pixels) => {
                let patches = layout::read_patches(self.payload, width, height)
                    .map_err(|rule| damaged(rule.to_owned()))?;
                for (rect, data) in patches {
                    let file = &self.payload[data];
                    let patch = codec::decode(self.codec, rect.width, rect.height, file)
                        .map_err(damaged)?;
                    delta::paste(width, &mut pixels, rect, &patch);
                }
                pixels
            }
        };
        if self.codec.is_lossless() && pixel_hash(&pixels) != self.pixels_sha256 {
            return Err(damaged(
                "the rebuilt pixels do not have the stored hash".to_owned(),
            ));
        }
        Ok(pixels)
    }
}

/// Rebuild the picture of the last frame of `chain`: a key frame first, then the delta frames
/// that lead to the last one, each the base of the next. The frames are not trusted: they
/// follow the rules that [`Store::open`] checks in a frame table, and every lossless frame is
/// checked against its pixel hash. The number of a frame in an error is its place in `chain`.
pub fn rebuild_chain(chain: &[Frame<'_>]) -> Result<Picture> {
    let invalid = Error::InvalidStore;
    let (key, deltas) = chain.split_first().ok_or(invalid("a chain has no frame"))?;
    if deltas.len() > MAX_CHAIN as usize {
        return Err(invalid("a chain has more than 16 delta frames"));
    }
    let (width, height) = (key.width, key.height);
    let sides = 1..=MAX_SIDE;
    if !sides.contains(&width) || !sides.contains(&height) {
        return Err(invalid(
            "a side of a frame is not between 1 and 65 535 pixels",
        ));
    }
    if u64::from(width) * u64::from(height) > MAX_PIXELS {
        return Err(invalid("a frame has more than 100 000 000 pixels"));
    }
    if deltas
        .iter()
        .any(|frame| (frame.width, frame.height) != (width, height))
    {
        return Err(invalid("a delta frame and its base have different sizes"));
    }
    if !deltas.is_empty() && chain.iter().any(|frame| !frame.codec.is_lossless()) {
        return Err(invalid("a delta frame or its base is lossy"));
    }
    let mut pixels = key.pixels(0, None)?;
    for (index, frame) in deltas.iter().enumerate() {
        pixels = frame.pixels(index + 1, Some(pixels))?;
    }
    Ok(Picture {
        width,
        height,
        pixels,
    })
}
