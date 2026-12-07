// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The C interface of the C++ vision kernels of Alyvix, as Rust declarations.
//!
//! The kernels are in `native/cpp/alyvix_kernels`; `alyvix_kernels.h` is the reference for
//! everything declared here. The build script takes OpenCV, Tesseract and Leptonica from
//! Conan, compiles the kernels and links everything statically.
//!
//! This crate is only the border. The safe interface is the crate `alyvix-vision`.

use std::ffi::{c_char, c_int};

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

unsafe extern "C" {
    /// Fills `versions` by asking each library. Both pointers may be null: without
    /// `versions` the kernel returns [`AX_INVALID_ARGUMENT`], without `error` it gives no
    /// text for a failure.
    pub fn ax_get_versions(versions: *mut AxVersions, error: *mut AxError) -> c_int;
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
