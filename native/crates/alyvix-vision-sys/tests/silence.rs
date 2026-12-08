// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The native libraries write nothing on the standard output or the standard error.
//!
//! Those streams belong to the host of the engine, which reads a protocol on them. Tesseract
//! and Leptonica have messages of their own for a start, for a page without text, for a
//! picture that is too small and for language data they cannot use.
//!
//! This test has no test harness, which writes on the standard output itself: it starts
//! itself a second time, lets that process use the kernels in the ways that make the libraries
//! talk, and fails when the process wrote one byte.

use std::env;
use std::ffi::{CString, c_int};
use std::fs::{self, File};
use std::io::BufReader;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use std::ptr;

use alyvix_vision_sys::{
    AX_LIBRARY_ERROR, AX_OK, AxOcr, AxScreen, AxVersions, ax_get_versions, ax_ocr_close,
    ax_ocr_open, ax_ocr_words,
};

/// Set for the second process.
const CHILD: &str = "ALYVIX_SILENCE_CHILD";

fn repository() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..")
}

/// The blue, green, red bytes of a PNG of the corpus, with its width and height.
fn read_picture(path: &Path) -> (Vec<u8>, usize, usize) {
    let file = File::open(path).unwrap_or_else(|problem| panic!("{}: {problem}", path.display()));
    let mut reader = png::Decoder::new(BufReader::new(file))
        .read_info()
        .expect("a PNG header");
    let mut pixels = vec![0; reader.output_buffer_size().expect("a picture that fits")];
    let frame = reader.next_frame(&mut pixels).expect("PNG pixels");
    let samples = frame.color_type.samples();
    assert!(samples >= 3, "the screenshots of the corpus have colours");
    let bgr = pixels[..frame.buffer_size()]
        .chunks_exact(samples)
        .flat_map(|pixel| [pixel[2], pixel[1], pixel[0]])
        .collect();
    (bgr, frame.width as usize, frame.height as usize)
}

fn open(data: &[u8]) -> (c_int, *mut AxOcr) {
    let language = CString::new("eng").expect("a name without a zero byte");
    let mut engine = ptr::null_mut();
    // SAFETY: `data` holds the bytes it says, `language` is zero-terminated, `engine` is
    // valid for a write, and no error text is asked.
    let status = unsafe {
        ax_ocr_open(
            data.as_ptr(),
            data.len(),
            language.as_ptr(),
            &raw mut engine,
            ptr::null_mut(),
        )
    };
    (status, engine)
}

/// Reads a whole picture and gives the number of its words.
fn read(engine: *mut AxOcr, bgr: &[u8], width: usize, height: usize) -> usize {
    let screen = AxScreen {
        bgr: bgr.as_ptr(),
        gray: ptr::null(),
        width: c_int::try_from(width).expect("a width of a picture"),
        height: c_int::try_from(height).expect("a height of a picture"),
    };
    let (mut word_count, mut text_size) = (0, 0);
    // SAFETY: the engine is open, `bgr` holds width x height x 3 bytes, the reading does not
    // use the gray form, and the sizes are valid for a write.
    let status = unsafe {
        ax_ocr_words(
            engine,
            &raw const screen,
            ptr::null(),
            &raw mut word_count,
            &raw mut text_size,
            ptr::null_mut(),
        )
    };
    assert_eq!(status, AX_OK);
    word_count
}

/// Uses the kernels in the ways that make the libraries talk. It must not print: a failed
/// check ends the process with a code and no text.
fn child() -> ExitCode {
    let mut versions = AxVersions {
        opencv: [0; 32],
        tesseract: [0; 32],
        leptonica: [0; 32],
    };
    // SAFETY: `versions` is valid for a write, and no error text is asked.
    if unsafe { ax_get_versions(&raw mut versions, ptr::null_mut()) } != AX_OK {
        return ExitCode::from(2);
    }

    // Bytes that are not language data: Tesseract cannot start.
    let (status, engine) = open(&[7; 4096]);
    if status != AX_LIBRARY_ERROR || !engine.is_null() {
        return ExitCode::from(3);
    }

    let Ok(data) = fs::read(repository().join("alyvix/ocr/tessdata/eng.traineddata")) else {
        return ExitCode::from(4);
    };
    let (status, engine) = open(&data);
    if status != AX_OK {
        return ExitCode::from(5);
    }
    let (bgr, width, height) =
        read_picture(&repository().join("tools/golden/corpus/screens/login.png"));
    let words = read(engine, &bgr, width, height);
    // A page without text, and a picture too small for a line of text.
    let blank = read(engine, &vec![255; 200 * 100 * 3], 200, 100);
    let tiny = read(engine, &[0; 2 * 2 * 3], 2, 2);
    // SAFETY: the engine was opened above and is not used after this.
    unsafe { ax_ocr_close(engine) };
    if words == 0 || blank != 0 || tiny != 0 {
        return ExitCode::from(6);
    }
    ExitCode::SUCCESS
}

fn main() -> ExitCode {
    if env::var_os(CHILD).is_some() {
        return child();
    }
    let program = env::current_exe().expect("the path of this test");
    let output = Command::new(program)
        .env(CHILD, "1")
        .output()
        .expect("the second process starts");
    let written = [
        ("standard output", &output.stdout),
        ("standard error", &output.stderr),
    ];
    let mut failed = !output.status.success();
    if failed {
        eprintln!("the second process ended with {}", output.status);
    }
    for (stream, bytes) in written {
        if !bytes.is_empty() {
            failed = true;
            eprintln!(
                "the kernels wrote on the {stream}:\n{}",
                String::from_utf8_lossy(bytes)
            );
        }
    }
    if failed {
        return ExitCode::FAILURE;
    }
    println!("the kernels wrote nothing on the standard output and the standard error: ok");
    ExitCode::SUCCESS
}
