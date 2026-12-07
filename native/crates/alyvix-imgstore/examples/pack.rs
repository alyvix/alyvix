// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! Pack the PNG files of a folder, in the order of their names, into one screenshot store:
//!
//! ```sh
//! cargo run --release -p alyvix-imgstore --example pack -- <folder of PNG files> <store.axs>
//! ```
//!
//! This is how the fixture `alyvix/spec/fixtures/imgstore/session.axs` is made.

use std::error::Error;
use std::fs::{self, File};
use std::io::BufReader;
use std::path::Path;

use alyvix_imgstore::{Codec, Picture, StoreWriter};

/// The pixels of a PNG file with 8 bits for each channel. An alpha channel is dropped.
fn read_png(path: &Path) -> Result<Picture, Box<dyn Error>> {
    let mut reader = png::Decoder::new(BufReader::new(File::open(path)?)).read_info()?;
    let size = reader
        .output_buffer_size()
        .ok_or("the picture is too large")?;
    let mut pixels = vec![0; size];
    let info = reader.next_frame(&mut pixels)?;
    pixels.truncate(info.buffer_size());
    let rgb = match (info.color_type, info.bit_depth) {
        (png::ColorType::Rgb, png::BitDepth::Eight) => pixels,
        (png::ColorType::Rgba, png::BitDepth::Eight) => pixels
            .chunks_exact(4)
            .flat_map(|pixel| [pixel[0], pixel[1], pixel[2]])
            .collect(),
        other => {
            return Err(format!("{}: not an 8-bit RGB picture: {other:?}", path.display()).into());
        }
    };
    Ok(Picture::new(info.width, info.height, rgb)?)
}

fn main() -> Result<(), Box<dyn Error>> {
    let arguments: Vec<String> = std::env::args().collect();
    let [_, folder, target] = arguments.as_slice() else {
        return Err("usage: pack <folder of PNG files> <store.axs>".into());
    };
    let mut files: Vec<_> = fs::read_dir(folder)?
        .map(|entry| entry.map(|entry| entry.path()))
        .collect::<Result<_, _>>()?;
    files.retain(|path| path.extension().is_some_and(|extension| extension == "png"));
    files.sort();

    let mut writer = StoreWriter::new(Codec::WebpLossless)?;
    let mut png_bytes = 0;
    for path in &files {
        writer.push(&read_png(path)?)?;
        png_bytes += fs::metadata(path)?.len();
    }
    let store = writer.finish()?;
    fs::write(target, &store)?;
    println!(
        "{} pictures, {png_bytes} bytes as PNG files, {} bytes as a store",
        files.len(),
        store.len()
    );
    Ok(())
}
