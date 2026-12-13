// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The C interface of the C++ vision kernels of Alyvix, as Rust declarations.
//!
//! The kernels are in `native/cpp/alyvix_kernels`; `alyvix_kernels.h` is the reference for
//! everything declared here. The build script takes OpenCV, Tesseract and Leptonica from
//! Conan, compiles the kernels and links everything statically.
//!
//! This crate is only the border. The safe interface is the crate `alyvix-vision`.

use std::ffi::{c_char, c_double, c_float, c_int};

/// Size of the text buffer of [`AxError`], with the closing zero.
pub const AX_MESSAGE_SIZE: usize = 256;
/// Size of each text buffer of [`AxVersions`], with the closing zero.
pub const AX_VERSION_SIZE: usize = 32;

/// The kernel did its work.
pub const AX_OK: c_int = 0;
/// An argument is missing or has a value that the kernel cannot use.
pub const AX_INVALID_ARGUMENT: c_int = 1;
/// OpenCV, Tesseract, Leptonica or the C++ library reported a failure.
pub const AX_LIBRARY_ERROR: c_int = 2;

/// Why a kernel failed: a zero-terminated English text for the technical log.
#[repr(C)]
pub struct AxError {
    pub message: [c_char; AX_MESSAGE_SIZE],
}

/// Versions of the libraries behind the kernels, as zero-terminated texts.
#[repr(C)]
pub struct AxVersions {
    pub opencv: [c_char; AX_VERSION_SIZE],
    pub tesseract: [c_char; AX_VERSION_SIZE],
    pub leptonica: [c_char; AX_VERSION_SIZE],
}

/// A screenshot in the two forms the searches need, both `width` x `height` pixels, row after
/// row without padding. `bgr` has three bytes for each pixel (blue, green, red); `gray` has
/// one byte for each pixel and is written by [`ax_to_gray`] from `bgr`.
#[repr(C)]
pub struct AxScreen {
    pub bgr: *const u8,
    pub gray: *const u8,
    pub width: c_int,
    pub height: c_int,
}

/// A picture to look for: `width` x `height` pixels of three bytes (blue, green, red).
#[repr(C)]
pub struct AxTemplate {
    pub bgr: *const u8,
    pub width: c_int,
    pub height: c_int,
}

/// A rectangle in the pixels of the screenshot.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct AxRectangle {
    pub x: c_int,
    pub y: c_int,
    pub width: c_int,
    pub height: c_int,
}

/// A place where a template was found, with the value of the comparison (1 is the same
/// picture).
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct AxMatch {
    pub x: c_int,
    pub y: c_int,
    pub width: c_int,
    pub height: c_int,
    pub score: c_double,
}

/// The settings of the contouring: the arguments of `ContouringManager` of Alyvix 4, with
/// the same names.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct AxContourParameters {
    pub canny_threshold1: c_double,
    pub canny_threshold2: c_double,
    pub canny_aperture_size: c_int,
    pub hough_threshold: c_int,
    pub hough_min_line_length: c_double,
    pub hough_max_line_gap: c_double,
    pub line_angle_tolerance: c_double,
    pub ellipse_width: c_int,
    pub ellipse_height: c_int,
    pub text_roi_emptiness: c_double,
    pub text_roi_proportion: c_double,
    pub image_roi_emptiness: c_double,
    pub vline_hw_proportion: c_double,
    pub vline_w_maxsize: c_int,
    pub hline_wh_proportion: c_double,
    pub hline_h_maxsize: c_int,
    pub rect_w_minsize: c_int,
    pub rect_h_minsize: c_int,
    pub rect_w_maxsize_01: c_int,
    pub rect_h_maxsize_01: c_int,
    pub rect_w_maxsize_02: c_int,
    pub rect_h_maxsize_02: c_int,
    pub rect_hw_proportion: c_double,
    pub rect_hw_w_maxsize: c_int,
    pub rect_wh_proportion: c_double,
    pub rect_wh_h_maxsize: c_int,
    pub hrect_proximity: c_int,
    pub vrect_proximity: c_int,
    pub vrect_others_proximity: c_int,
    pub hrect_others_proximity: c_int,
}

/// A list of rectangles that a kernel fills: it writes at most `capacity` of them into
/// `boxes` and always sets `count` to the number it found.
#[repr(C)]
pub struct AxRectangleList {
    pub boxes: *mut AxRectangle,
    pub capacity: usize,
    pub count: usize,
}

/// An OCR engine: Tesseract with the data of one language in memory. It is made by
/// [`ax_ocr_open`] and given back with [`ax_ocr_close`]; Rust only holds its address.
#[repr(C)]
pub struct AxOcr {
    _opaque: [u8; 0],
}

/// A word that an engine read. Its rectangle goes from (`left`, `top`) to (`right`,
/// `bottom`) in the pixels of the area that was read. `confidence` goes from 0 to 100. Its
/// text is `text_size` bytes of UTF-8 that start at `text_offset` in the text of all the
/// words.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct AxWord {
    pub left: c_int,
    pub top: c_int,
    pub right: c_int,
    pub bottom: c_int,
    pub confidence: c_float,
    pub text_offset: usize,
    pub text_size: usize,
}

// In every function `error` may be null: the kernel then gives no text for a failure.
unsafe extern "C" {
    /// Fills `versions` by asking each library. Without `versions` the kernel returns
    /// [`AX_INVALID_ARGUMENT`].
    pub fn ax_get_versions(versions: *mut AxVersions, error: *mut AxError) -> c_int;

    /// Writes into `gray` the gray form of `bgr`. `bgr` must hold `width` x `height` x 3
    /// bytes and `gray` must have room for `width` x `height` bytes.
    pub fn ax_to_gray(
        bgr: *const u8,
        width: c_int,
        height: c_int,
        gray: *mut u8,
        error: *mut AxError,
    ) -> c_int;

    /// The places where `wanted` matches with at least `likelihood`, in the order of
    /// Alyvix 4. `area` is null for the whole screenshot. At most `capacity` results are
    /// written to `matches`, and `count` always gets the number that was found. `best` gets
    /// the highest value of the comparison in the area, also under `likelihood`, or NaN when
    /// there is none.
    pub fn ax_match_template(
        screen: *const AxScreen,
        area: *const AxRectangle,
        wanted: *const AxTemplate,
        likelihood: c_double,
        match_colors: c_int,
        scaling_factor: c_double,
        matches: *mut AxMatch,
        capacity: usize,
        count: *mut usize,
        best: *mut c_double,
        error: *mut AxError,
    ) -> c_int;

    /// The closed outlines whose bounding rectangle is inside the limits, in the order of
    /// Alyvix 4. It reads only `bgr` of the screenshot. `area` is null for the whole
    /// screenshot. At most `capacity` results are written to `found`, and `count` always
    /// gets the number that was found.
    pub fn ax_find_rectangles(
        screen: *const AxScreen,
        area: *const AxRectangle,
        min_width: c_int,
        max_width: c_int,
        min_height: c_int,
        max_height: c_int,
        scaling_factor: c_double,
        found: *mut AxRectangle,
        capacity: usize,
        count: *mut usize,
        error: *mut AxError,
    ) -> c_int;

    /// The boxes of pictures, of rectangles and of text that the contouring of Alyvix 4 sees
    /// in the whole screenshot, each kind in the order of Alyvix 4. It reads only `bgr` of
    /// the screenshot, made smaller by `scaling_factor` first; the boxes are in the pixels of
    /// that smaller picture.
    pub fn ax_auto_contour(
        screen: *const AxScreen,
        scaling_factor: c_double,
        parameters: *const AxContourParameters,
        image_boxes: *mut AxRectangleList,
        rect_boxes: *mut AxRectangleList,
        text_boxes: *mut AxRectangleList,
        error: *mut AxError,
    ) -> c_int;

    /// Opens an engine with the `size` bytes of a Tesseract language file at `language_data`
    /// and the zero-terminated name of its language, and writes it to `ocr`. The bytes are
    /// copied. On a failure `ocr` gets null.
    pub fn ax_ocr_open(
        language_data: *const u8,
        size: usize,
        language: *const c_char,
        ocr: *mut *mut AxOcr,
        error: *mut AxError,
    ) -> c_int;

    /// Closes an engine of [`ax_ocr_open`], which must not be used after it. Null is
    /// accepted.
    pub fn ax_ocr_close(ocr: *mut AxOcr);

    /// Reads the words of an area of the screenshot (null for the whole of it) as Alyvix 4
    /// does. It reads only `bgr` of the screenshot. The words stay in the engine;
    /// `word_count` gets their number and `text_size` the bytes of all their texts. An
    /// engine must not be used by two threads at the same time.
    pub fn ax_ocr_words(
        ocr: *mut AxOcr,
        screen: *const AxScreen,
        area: *const AxRectangle,
        word_count: *mut usize,
        text_size: *mut usize,
        error: *mut AxError,
    ) -> c_int;

    /// Copies the words of the last reading into `words` and their texts into `text`. With
    /// less room than [`ax_ocr_words`] said it writes nothing and returns
    /// [`AX_INVALID_ARGUMENT`].
    pub fn ax_ocr_copy_words(
        ocr: *const AxOcr,
        words: *mut AxWord,
        word_capacity: usize,
        text: *mut c_char,
        text_capacity: usize,
        error: *mut AxError,
    ) -> c_int;
}

#[cfg(test)]
mod tests {
    use std::ptr;

    use super::*;

    fn text(buffer: &[c_char]) -> String {
        let bytes = buffer
            .iter()
            .take_while(|&&byte| byte != 0)
            .map(|&byte| byte as u8)
            .collect();
        String::from_utf8(bytes).expect("the kernels write UTF-8")
    }

    fn no_error() -> AxError {
        AxError {
            message: [0; AX_MESSAGE_SIZE],
        }
    }

    #[test]
    fn the_three_libraries_are_linked_and_say_their_version() {
        let mut versions = AxVersions {
            opencv: [0; AX_VERSION_SIZE],
            tesseract: [0; AX_VERSION_SIZE],
            leptonica: [0; AX_VERSION_SIZE],
        };
        let mut error = no_error();
        // SAFETY: both pointers are valid for a write of their structure.
        let status = unsafe { ax_get_versions(&raw mut versions, &raw mut error) };

        assert_eq!(status, AX_OK, "{}", text(&error.message));
        // The versions are the ones of `native/conan/conanfile.txt` and its lock file.
        assert_eq!(text(&versions.opencv), "4.14.0");
        assert_eq!(text(&versions.tesseract), "5.5.3");
        assert_eq!(text(&versions.leptonica), "1.87.0");
    }

    #[test]
    fn a_missing_place_for_the_result_is_refused_with_a_reason() {
        let mut error = no_error();
        // SAFETY: the kernel accepts a null `versions`, and `error` is valid for a write.
        let status = unsafe { ax_get_versions(ptr::null_mut(), &raw mut error) };

        assert_eq!(status, AX_INVALID_ARGUMENT);
        assert_eq!(text(&error.message), "there is no place for the versions");
    }

    #[test]
    fn a_failure_without_a_place_for_the_reason_is_still_reported() {
        // SAFETY: the kernel accepts null for both pointers.
        let status = unsafe { ax_get_versions(ptr::null_mut(), ptr::null_mut()) };

        assert_eq!(status, AX_INVALID_ARGUMENT);
    }
}
