// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The vision of Alyvix: the C++ kernels of `alyvix-vision-sys` behind a safe interface.
//!
//! - [`Screenshot`] owns the pixels of a picture and its gray form, made once for all the
//!   searches on it.
//! - [`ImageSearch`] and [`RectangleSearch`] look for one component, in the whole screenshot
//!   or in an area of it; [`auto_contour`] gives the boxes that the editor offers.
//! - [`OcrEngine`] reads the words of an area with Tesseract; [`read_on_this_thread`] reads
//!   with the engine that the thread keeps for a language.
//! - [`find_object`] looks for an object: the main component of each group, and around each
//!   place of a main its sub components, as `EngineManager.worker` of Alyvix 3 does. What a
//!   text sub means (patterns, numbers, dates) is decided by the caller.
//!
//! Every function gives the results of Alyvix 3; the golden corpus (`tools/golden`) checks it.

mod object;
mod ocr;
mod search;

use std::ffi::c_int;

use alyvix_vision_sys::{
    AX_INVALID_ARGUMENT, AX_LIBRARY_ERROR, AX_MESSAGE_SIZE, AX_OK, AxError, AxRectangle, AxScreen,
    ax_to_gray,
};

pub use object::{
    Group, MainComponent, MainFound, ObjectFound, Region, Sub, SubComponent, TextReading,
    find_object,
};
pub use ocr::{Language, OcrEngine, Word, read_on_this_thread};
pub use search::{
    CONTOUR_PARAMETERS, ContourParameters, Contours, ImageFound, ImageSearch, Match,
    RectangleSearch, auto_contour,
};

/// Why a kernel refused or failed.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Status {
    /// An argument is missing or has a value that the kernel cannot use.
    InvalidArgument,
    /// OpenCV, Tesseract, Leptonica or the C++ library reported a failure.
    LibraryError,
    /// A status that the C interface does not define.
    Unknown(i32),
}

/// What went wrong in the vision. The texts are English and meant for the technical log,
/// not for the user of a test case.
#[derive(Debug, thiserror::Error)]
pub enum Error {
    /// A value given to this crate was refused before any kernel ran.
    #[error("the vision input is not valid: {0}")]
    InvalidInput(&'static str),

    /// A kernel returned a status other than success, with the reason it wrote.
    #[error("the vision kernel {kernel} failed ({status:?}): {message}")]
    Kernel {
        kernel: &'static str,
        status: Status,
        message: String,
    },

    /// A kernel gave a result that breaks the rules of the C interface.
    #[error("the vision kernel {kernel} gave a result that cannot be used: {reason}")]
    InvalidOutput {
        kernel: &'static str,
        reason: &'static str,
    },
}

/// A rectangle in the pixels of a screenshot.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Rectangle {
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
}

impl Rectangle {
    fn to_kernel(self) -> AxRectangle {
        AxRectangle {
            x: self.x,
            y: self.y,
            width: self.width,
            height: self.height,
        }
    }
}

impl From<AxRectangle> for Rectangle {
    fn from(place: AxRectangle) -> Self {
        Self {
            x: place.x,
            y: place.y,
            width: place.width,
            height: place.height,
        }
    }
}

/// A picture to search: blue, green, red bytes (the order of Alyvix 3), row after row, and
/// its gray form.
pub struct Screenshot {
    bgr: Vec<u8>,
    gray: Vec<u8>,
    width: i32,
    height: i32,
}

impl Screenshot {
    /// Takes `width` x `height` pixels of three bytes each, and makes the gray form as
    /// Alyvix 3 makes it for every screenshot.
    pub fn new(bgr: Vec<u8>, width: usize, height: usize) -> Result<Self, Error> {
        let (Ok(kernel_width), Ok(kernel_height)) =
            (c_int::try_from(width), c_int::try_from(height))
        else {
            return Err(Error::InvalidInput("the screenshot is too large"));
        };
        let pixels = width
            .checked_mul(height)
            .filter(|&pixels| pixels > 0)
            .ok_or(Error::InvalidInput(
                "the screenshot has no pixels or is too large",
            ))?;
        if pixels.checked_mul(3) != Some(bgr.len()) {
            return Err(Error::InvalidInput(
                "the screenshot does not have three bytes for each pixel",
            ));
        }
        let mut gray = vec![0; pixels];
        let mut error = no_error();
        // SAFETY: `bgr` holds width x height x 3 bytes and `gray` has room for width x height
        // (both checked above), and `error` is valid for a write.
        let status = unsafe {
            ax_to_gray(
                bgr.as_ptr(),
                kernel_width,
                kernel_height,
                gray.as_mut_ptr(),
                &raw mut error,
            )
        };
        checked("ax_to_gray", status, &error)?;
        Ok(Self {
            bgr,
            gray,
            width: kernel_width,
            height: kernel_height,
        })
    }

    /// The pixels of `area` as a template, as Alyvix 3 cuts a component out of the
    /// screenshot it was drawn on.
    pub fn crop(&self, area: Rectangle) -> Result<Template, Error> {
        let inside = area.x >= 0
            && area.y >= 0
            && area.width > 0
            && area.height > 0
            && area.width <= self.width - area.x
            && area.height <= self.height - area.y;
        if !inside {
            return Err(Error::InvalidInput(
                "the template is empty or not inside the screenshot",
            ));
        }
        // Every value is positive and inside the screenshot, so the conversions cannot fail.
        let [x, y, width, height, row] = [area.x, area.y, area.width, area.height, self.width]
            .map(|number| usize::try_from(number).unwrap_or_default());
        let bgr = (y..y + height)
            .flat_map(|line| {
                let start = (line * row + x) * 3;
                &self.bgr[start..start + width * 3]
            })
            .copied()
            .collect();
        Ok(Template {
            bgr,
            width: area.width,
            height: area.height,
        })
    }

    fn as_kernel(&self) -> AxScreen {
        AxScreen {
            bgr: self.bgr.as_ptr(),
            gray: self.gray.as_ptr(),
            width: self.width,
            height: self.height,
        }
    }
}

/// A picture to look for: blue, green, red bytes, cut out of a screenshot with
/// [`Screenshot::crop`].
#[derive(Clone)]
pub struct Template {
    bgr: Vec<u8>,
    width: i32,
    height: i32,
}

fn no_error() -> AxError {
    AxError {
        message: [0; AX_MESSAGE_SIZE],
    }
}

/// Turns the status of a kernel into a result, with the reason the kernel wrote.
fn checked(kernel: &'static str, status: c_int, error: &AxError) -> Result<(), Error> {
    let status = match status {
        AX_OK => return Ok(()),
        AX_INVALID_ARGUMENT => Status::InvalidArgument,
        AX_LIBRARY_ERROR => Status::LibraryError,
        other => Status::Unknown(other),
    };
    let bytes: Vec<u8> = error
        .message
        .iter()
        .take_while(|&&byte| byte != 0)
        .map(|&byte| byte as u8)
        .collect();
    Err(Error::Kernel {
        kernel,
        status,
        message: String::from_utf8_lossy(&bytes).into_owned(),
    })
}
