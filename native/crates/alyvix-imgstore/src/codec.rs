// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! One image file (PNG or WebP) to and from RGB pixels. A key frame is one such file and so is
//! every patch of a delta frame.
//!
//! WebP is written by libwebp (the `webp` crate) and read by `image-webp`. The pure Rust
//! encoder of `image-webp` gives lossless files larger than PNG for screenshots; libwebp gives
//! files about four times smaller than PNG. Reading stays in Rust without `unsafe`, because the
//! bytes of a store are not trusted, while the encoder only sees pixels the caller gave.

use std::io::Cursor;

use image_webp::WebPDecoder;

use crate::Picture;
use crate::error::{Error, Result};

/// How the image files of a frame are compressed. The numbers are those of the file format.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Codec {
    WebpLossless = 0,
    Png = 1,
    /// Only for key frames, and only when the caller asks for it: the pixels are not exact.
    WebpLossy = 2,
}

impl Codec {
    pub(crate) fn from_byte(byte: u8) -> Option<Self> {
        [Codec::WebpLossless, Codec::Png, Codec::WebpLossy]
            .into_iter()
            .find(|codec| *codec as u8 == byte)
    }

    pub fn is_lossless(self) -> bool {
        self != Codec::WebpLossy
    }
}

/// The longest side WebP can store.
pub(crate) const WEBP_MAX_SIDE: u32 = 16_383;
/// What a decoder may allocate on top of the pixels themselves.
const DECODER_OVERHEAD: usize = 64 * 1024 * 1024;

/// `quality` is used by the lossy codec only.
pub(crate) fn encode(
    codec: Codec,
    width: u32,
    height: u32,
    rgb: &[u8],
    quality: u8,
) -> Result<Vec<u8>> {
    let mut file = Vec::new();
    match codec {
        Codec::Png => {
            let mut encoder = png::Encoder::new(&mut file, width, height);
            encoder.set_color(png::ColorType::Rgb);
            encoder.set_depth(png::BitDepth::Eight);
            let mut writer = encoder.write_header().map_err(encoding)?;
            writer.write_image_data(rgb).map_err(encoding)?;
            writer.finish().map_err(encoding)?;
        }
        Codec::WebpLossless | Codec::WebpLossy => {
            // For a lossless file the number is the effort of libwebp, not a quality: 75 is
            // its default.
            let (lossless, quality) = match codec {
                Codec::WebpLossy => (false, f32::from(quality)),
                _ => (true, 75.0),
            };
            let memory = webp::Encoder::from_rgb(rgb, width, height)
                .encode_simple(lossless, quality)
                .map_err(|err| Error::Encoding(format!("{err:?}")))?;
            file.extend_from_slice(&memory);
        }
    }
    Ok(file)
}

fn encoding(err: impl std::fmt::Display) -> Error {
    Error::Encoding(err.to_string())
}

/// Decode an image file that must hold exactly `width` x `height` pixels without alpha, in
/// the given codec. The error is the reason, for the caller to put the frame number next to.
pub(crate) fn decode(
    codec: Codec,
    width: u32,
    height: u32,
    file: &[u8],
) -> std::result::Result<Vec<u8>, String> {
    const WRONG_SIZE: &str = "an image file does not have the stated size";
    const WRONG_KIND: &str = "an image file is not of the codec of its frame, or has alpha";
    // The caller checked that the picture has at most 100 000 000 pixels.
    let size = width as usize * height as usize * 3;
    let mut rgb = vec![0; size];
    match codec {
        Codec::Png => {
            let limits = png::Limits {
                bytes: size + DECODER_OVERHEAD,
            };
            let mut reader = png::Decoder::new_with_limits(Cursor::new(file), limits)
                .read_info()
                .map_err(|err| err.to_string())?;
            let info = reader.info();
            if (info.width, info.height) != (width, height) {
                return Err(WRONG_SIZE.to_owned());
            }
            let plain_rgb = info.color_type == png::ColorType::Rgb
                && info.bit_depth == png::BitDepth::Eight
                && !info.interlaced
                && info.trns.is_none();
            if !plain_rgb || info.is_animated() {
                return Err(WRONG_KIND.to_owned());
            }
            reader.next_frame(&mut rgb).map_err(|err| err.to_string())?;
        }
        Codec::WebpLossless | Codec::WebpLossy => {
            let mut decoder = WebPDecoder::new(Cursor::new(file)).map_err(|err| err.to_string())?;
            decoder.set_memory_limit(size + DECODER_OVERHEAD);
            if decoder.dimensions() != (width, height) {
                return Err(WRONG_SIZE.to_owned());
            }
            let lossy = decoder.is_lossy();
            if decoder.has_alpha() || decoder.is_animated() || lossy != (codec == Codec::WebpLossy)
            {
                return Err(WRONG_KIND.to_owned());
            }
            decoder
                .read_image(&mut rgb)
                .map_err(|err| err.to_string())?;
        }
    }
    Ok(rgb)
}

/// Decode a PNG file of any colour type and bit depth, such as a screenshot of a browser. The
/// alpha channel is dropped. The size is checked before the pixels are decoded.
pub(crate) fn decode_png(file: &[u8]) -> Result<Picture> {
    const UNREADABLE: &str = "the PNG file cannot be read";
    let limits = png::Limits {
        bytes: DECODER_OVERHEAD,
    };
    let mut decoder = png::Decoder::new_with_limits(Cursor::new(file), limits);
    // Palette, grey levels and 16-bit samples become 8-bit samples.
    decoder.set_transformations(png::Transformations::normalize_to_color8());
    let mut reader = decoder
        .read_info()
        .map_err(|_| Error::InvalidPicture(UNREADABLE))?;
    let (width, height) = reader.info().size();
    Picture::check_size(width, height)?;
    let size = reader
        .output_buffer_size()
        .ok_or(Error::InvalidPicture(UNREADABLE))?;
    let mut samples = vec![0; size];
    let frame = reader
        .next_frame(&mut samples)
        .map_err(|_| Error::InvalidPicture(UNREADABLE))?;
    samples.truncate(frame.buffer_size());
    let rgb = match frame.color_type {
        png::ColorType::Rgb => samples,
        png::ColorType::Rgba => samples
            .chunks_exact(4)
            .flat_map(|pixel| [pixel[0], pixel[1], pixel[2]])
            .collect(),
        png::ColorType::Grayscale => samples.iter().flat_map(|&grey| [grey; 3]).collect(),
        png::ColorType::GrayscaleAlpha => samples
            .chunks_exact(2)
            .flat_map(|pixel| [pixel[0]; 3])
            .collect(),
        // The transformations above expand a palette.
        png::ColorType::Indexed => return Err(Error::InvalidPicture(UNREADABLE)),
    };
    Picture::new(frame.width, frame.height, rgb)
}
