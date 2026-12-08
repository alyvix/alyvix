// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! Text reading with Tesseract: an engine for one language, and one engine for each thread
//! that reads.

use std::cell::RefCell;
use std::ffi::{CString, c_char};
use std::ptr::{self, NonNull};
use std::sync::Arc;

use alyvix_vision_sys::{
    AxOcr, AxWord, ax_ocr_close, ax_ocr_copy_words, ax_ocr_open, ax_ocr_words,
};

use crate::{Error, Rectangle, Screenshot, checked, no_error};

/// The data of one Tesseract language (`eng.traineddata`) with the name of the language
/// (`eng`). The bytes are shared: every engine that opens them makes its own copy.
#[derive(Clone)]
pub struct Language {
    name: CString,
    data: Arc<[u8]>,
}

impl Language {
    pub fn new(name: &str, data: Arc<[u8]>) -> Result<Self, Error> {
        if name.is_empty() || data.is_empty() {
            return Err(Error::InvalidInput(
                "a language needs a name and its language data",
            ));
        }
        let name = CString::new(name)
            .map_err(|_| Error::InvalidInput("the name of a language has a zero byte"))?;
        Ok(Self { name, data })
    }
}

/// A word that an engine read: its text, its rectangle from (`left`, `top`) to (`right`,
/// `bottom`) in the pixels of the area that was read, and the confidence of Tesseract, from 0
/// to 100.
#[derive(Debug, Clone, PartialEq)]
pub struct Word {
    pub text: String,
    pub left: i32,
    pub top: i32,
    pub right: i32,
    pub bottom: i32,
    pub confidence: f32,
}

/// Tesseract with the data of one language. Opening one is slow, so it is kept for many
/// readings. It can move to another thread, but two threads cannot use it at the same time.
pub struct OcrEngine {
    engine: NonNull<AxOcr>,
}

// SAFETY: the kernels tie an engine to no thread; they only ask that one thread at a time uses
// it. Every reading takes `&mut self`, and the engine is not `Sync`, so no two threads can
// reach it together.
unsafe impl Send for OcrEngine {}

impl OcrEngine {
    pub fn open(language: &Language) -> Result<Self, Error> {
        let mut engine = ptr::null_mut();
        let mut error = no_error();
        // SAFETY: `data` holds the bytes it says, the name is zero-terminated, and `engine`
        // and `error` are valid for a write. The kernel copies the bytes.
        let status = unsafe {
            ax_ocr_open(
                language.data.as_ptr(),
                language.data.len(),
                language.name.as_ptr(),
                &raw mut engine,
                &raw mut error,
            )
        };
        checked("ax_ocr_open", status, &error)?;
        let engine = NonNull::new(engine).ok_or(Error::InvalidOutput {
            kernel: "ax_ocr_open",
            reason: "no engine after a success",
        })?;
        Ok(Self { engine })
    }

    /// Port of the reading of `TextManager._find_sub` (Alyvix 4): the words of `area` (the
    /// whole screenshot without one), in the order Tesseract gives them.
    pub fn read(
        &mut self,
        screen: &Screenshot,
        area: Option<Rectangle>,
    ) -> Result<Vec<Word>, Error> {
        let kernel_screen = screen.as_kernel();
        let area = area.map(Rectangle::to_kernel);
        let (mut word_count, mut text_size) = (0, 0);
        let mut error = no_error();
        // SAFETY: the engine is open and `&mut self` keeps other users away, the screenshot
        // points to buffers of the size it says, the area is null or valid for a read, and
        // the sizes and `error` are valid for a write.
        let status = unsafe {
            ax_ocr_words(
                self.engine.as_ptr(),
                &raw const kernel_screen,
                area.as_ref().map_or(ptr::null(), ptr::from_ref),
                &raw mut word_count,
                &raw mut text_size,
                &raw mut error,
            )
        };
        checked("ax_ocr_words", status, &error)?;

        let mut words = vec![AxWord::default(); word_count];
        let mut text = vec![0u8; text_size];
        // SAFETY: the engine is open, `words` and `text` have the room that the reading asked
        // for, and `error` is valid for a write.
        let status = unsafe {
            ax_ocr_copy_words(
                self.engine.as_ptr(),
                words.as_mut_ptr(),
                words.len(),
                text.as_mut_ptr().cast::<c_char>(),
                text.len(),
                &raw mut error,
            )
        };
        checked("ax_ocr_copy_words", status, &error)?;

        words
            .iter()
            .map(|word| {
                let bytes = word
                    .text_offset
                    .checked_add(word.text_size)
                    .and_then(|end| text.get(word.text_offset..end))
                    .ok_or(Error::InvalidOutput {
                        kernel: "ax_ocr_copy_words",
                        reason: "a word points outside the text",
                    })?;
                let text = String::from_utf8(bytes.to_vec()).map_err(|_| Error::InvalidOutput {
                    kernel: "ax_ocr_copy_words",
                    reason: "a word is not UTF-8",
                })?;
                Ok(Word {
                    text,
                    left: word.left,
                    top: word.top,
                    right: word.right,
                    bottom: word.bottom,
                    confidence: word.confidence,
                })
            })
            .collect()
    }
}

impl Drop for OcrEngine {
    fn drop(&mut self) {
        // SAFETY: the engine was opened by `ax_ocr_open` and nothing uses it after this.
        unsafe { ax_ocr_close(self.engine.as_ptr()) };
    }
}

thread_local! {
    /// The engines of this thread, each with the language it was opened for. An engine is
    /// opened the first time the thread reads that language, and closed when the thread ends.
    static ENGINES: RefCell<Vec<(Language, OcrEngine)>> = const { RefCell::new(Vec::new()) };
}

/// Reads `area` with the engine of this thread for `language`, and opens that engine first
/// when the thread has none. `area` must be inside the screenshot.
pub fn read_on_this_thread(
    language: &Language,
    screen: &Screenshot,
    area: Rectangle,
) -> Result<Vec<Word>, Error> {
    ENGINES.with_borrow_mut(|engines| {
        let index = match engines
            .iter()
            .position(|(opened, _)| opened.name == language.name)
        {
            Some(index) if Arc::ptr_eq(&engines[index].0.data, &language.data) => index,
            // Other data for the same language replaces the engine, so a caller that loads
            // the data again does not leave old engines behind.
            Some(index) => {
                engines[index] = (language.clone(), OcrEngine::open(language)?);
                index
            }
            None => {
                engines.push((language.clone(), OcrEngine::open(language)?));
                engines.len() - 1
            }
        };
        engines[index].1.read(screen, Some(area))
    })
}
