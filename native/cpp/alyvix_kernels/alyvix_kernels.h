// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// C interface of the vision kernels of Alyvix.
//
// Rules of every kernel:
// - It returns AX_OK or another value of `ax_status`. No C++ exception leaves a kernel.
// - Every buffer and structure belongs to the caller. A kernel gives back nothing that the
//   caller must free.
// - When it fails and `error` is not NULL, it writes there a short English text for the
//   technical log. The text is not meant for the user of a test case.

#ifndef ALYVIX_KERNELS_H
#define ALYVIX_KERNELS_H

#ifdef __cplusplus
extern "C" {
#endif

// Sizes of the text buffers, with the closing zero.
#define AX_MESSAGE_SIZE 256
#define AX_VERSION_SIZE 32

typedef enum ax_status {
    AX_OK = 0,
    // An argument is missing or has a value that the kernel cannot use.
    AX_INVALID_ARGUMENT = 1,
    // OpenCV, Tesseract, Leptonica or the C++ library reported a failure.
    AX_LIBRARY_ERROR = 2
} ax_status;

// Why a kernel failed. Always zero-terminated; longer texts are cut.
typedef struct ax_error {
    char message[AX_MESSAGE_SIZE];
} ax_error;

// Versions of the libraries behind the kernels, as zero-terminated texts.
typedef struct ax_versions {
    char opencv[AX_VERSION_SIZE];
    char tesseract[AX_VERSION_SIZE];
    char leptonica[AX_VERSION_SIZE];
} ax_versions;

// Fills `versions` by asking each library, so it also shows that the three are linked.
int ax_get_versions(ax_versions *versions, ax_error *error);

#ifdef __cplusplus
}
#endif

#endif
