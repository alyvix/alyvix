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

#include <stddef.h>
#include <stdint.h>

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

// A screenshot in the two forms the searches need, both `width` x `height` pixels, row after
// row without padding. `bgr` has three bytes for each pixel: blue, green, red, the order of
// Alyvix 4. `gray` has one byte for each pixel and is written by `ax_to_gray` from `bgr`.
typedef struct ax_screen {
    const uint8_t *bgr;
    const uint8_t *gray;
    int width;
    int height;
} ax_screen;

// A picture to look for: `width` x `height` pixels of three bytes (blue, green, red).
typedef struct ax_template {
    const uint8_t *bgr;
    int width;
    int height;
} ax_template;

// A rectangle in the pixels of the screenshot.
typedef struct ax_rectangle {
    int x;
    int y;
    int width;
    int height;
} ax_rectangle;

// A place where a template was found, with the value of the comparison (1 is the same
// picture).
typedef struct ax_match {
    int x;
    int y;
    int width;
    int height;
    double score;
} ax_match;

// Writes into `gray` (`width` x `height` bytes) the gray form of `bgr` (three bytes for each
// pixel), as Alyvix 4 makes it for every screenshot.
int ax_to_gray(const uint8_t *bgr, int width, int height, uint8_t *gray, ax_error *error);

// The searches below write their results in the order of Alyvix 4. They write at most
// `capacity` results and always set `count` to the number they found: when `count` is larger
// than `capacity`, the caller repeats the call with more room.
//
// `area` is the part of the screenshot to search, already inside the screenshot; NULL is the
// whole screenshot. `scaling_factor` is the scaling of the screen (1 for 100 %): results
// closer to an earlier one than a distance that grows with it are dropped.

// Port of `ImageManager.find` (Alyvix 4, alyvix/core/engine/image.py): the places where the
// template matches with at least `likelihood`, and, when `match_colors` is not zero, also has
// about the same colours.
int ax_match_template(const ax_screen *screen, const ax_rectangle *area,
                      const ax_template *wanted, double likelihood, int match_colors,
                      double scaling_factor, ax_match *matches, size_t capacity, size_t *count,
                      ax_error *error);

// Port of `RectangleManager.find` (Alyvix 4, alyvix/core/engine/rectangle.py): the closed
// outlines whose bounding rectangle has a width and a height inside the limits. It reads only
// `bgr` of the screenshot.
int ax_find_rectangles(const ax_screen *screen, const ax_rectangle *area, int min_width,
                       int max_width, int min_height, int max_height, double scaling_factor,
                       ax_rectangle *found, size_t capacity, size_t *count, ax_error *error);

#ifdef __cplusplus
}
#endif

#endif
