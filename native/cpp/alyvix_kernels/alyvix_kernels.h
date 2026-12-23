// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// C interface of the vision kernels of Alyvix.
//
// Rules of every kernel:
// - It returns AX_OK or another value of `ax_status`. No C++ exception leaves a kernel.
// - Every buffer and structure belongs to the caller. A kernel gives back nothing that the
//   caller must free. The only exception is an OCR engine, which the caller gives back
//   with `ax_ocr_close`.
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
// Alyvix 3. `gray` has one byte for each pixel and is written by `ax_to_gray` from `bgr`.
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
// pixel), as Alyvix 3 makes it for every screenshot.
int ax_to_gray(const uint8_t *bgr, int width, int height, uint8_t *gray, ax_error *error);

// The searches below write their results in the order of Alyvix 3. They write at most
// `capacity` results and always set `count` to the number they found: when `count` is larger
// than `capacity`, the caller repeats the call with more room.
//
// `area` is the part of the screenshot to search, already inside the screenshot; NULL is the
// whole screenshot. `scaling_factor` is the scaling of the screen (1 for 100 %): results
// closer to an earlier one than a distance that grows with it are dropped.

// Port of `ImageManager.find` (Alyvix 3, alyvix/core/engine/image.py): the places where the
// template matches with at least `likelihood`, and, when `match_colors` is not zero, also has
// about the same colours. `best` gets the highest value of the comparison in the area, before
// the likelihood and the colours are checked, also when no place reaches the likelihood; a
// value that is not finite is left out. It gets NaN when no value is left: an area not
// larger than the template, for example.
int ax_match_template(const ax_screen *screen, const ax_rectangle *area,
                      const ax_template *wanted, double likelihood, int match_colors,
                      double scaling_factor, ax_match *matches, size_t capacity, size_t *count,
                      double *best, ax_error *error);

// Port of `RectangleManager.find` (Alyvix 3, alyvix/core/engine/rectangle.py): the closed
// outlines whose bounding rectangle has a width and a height inside the limits. It reads only
// `bgr` of the screenshot.
int ax_find_rectangles(const ax_screen *screen, const ax_rectangle *area, int min_width,
                       int max_width, int min_height, int max_height, double scaling_factor,
                       ax_rectangle *found, size_t capacity, size_t *count, ax_error *error);

// The settings of the contouring: the arguments of `ContouringManager` of Alyvix 3, with the
// same names. Every caller of Alyvix 3 gives the same values (the editor in
// alyvix/ide/server/views, the text search in alyvix/core/engine/text.py).
typedef struct ax_contour_parameters {
    double canny_threshold1;
    double canny_threshold2;
    int canny_aperture_size;
    int hough_threshold;
    double hough_min_line_length;
    double hough_max_line_gap;
    double line_angle_tolerance;
    int ellipse_width;
    int ellipse_height;
    double text_roi_emptiness;
    double text_roi_proportion;
    double image_roi_emptiness;
    double vline_hw_proportion;
    int vline_w_maxsize;
    double hline_wh_proportion;
    int hline_h_maxsize;
    int rect_w_minsize;
    int rect_h_minsize;
    int rect_w_maxsize_01;
    int rect_h_maxsize_01;
    int rect_w_maxsize_02;
    int rect_h_maxsize_02;
    double rect_hw_proportion;
    int rect_hw_w_maxsize;
    double rect_wh_proportion;
    int rect_wh_h_maxsize;
    int hrect_proximity;
    int vrect_proximity;
    int vrect_others_proximity;
    int hrect_others_proximity;
} ax_contour_parameters;

// A list of rectangles that a kernel fills: it writes at most `capacity` of them into `boxes`
// and always sets `count` to the number it found.
typedef struct ax_rectangle_list {
    ax_rectangle *boxes;
    size_t capacity;
    size_t count;
} ax_rectangle_list;

// Port of `ContouringManager.auto_contouring` (Alyvix 3, alyvix/core/contouring.py) with its
// readers `getImageBoxes`, `getRectBoxes` and `getTextBoxes`: the boxes of pictures, of
// rectangles and of text that the contouring sees in the whole screenshot, each kind in the
// order of Alyvix 3. It reads only `bgr` of the screenshot. The screenshot is first made
// smaller by `scaling_factor` (1 for 100 %), and the boxes are in the pixels of that smaller
// picture, as the readers give them to every caller of Alyvix 3.
int ax_auto_contour(const ax_screen *screen, double scaling_factor,
                    const ax_contour_parameters *parameters, ax_rectangle_list *image_boxes,
                    ax_rectangle_list *rect_boxes, ax_rectangle_list *text_boxes,
                    ax_error *error);

// An OCR engine: Tesseract with the data of one language in memory. Opening one is slow, so
// the caller keeps it for many readings. An engine works for one thread at a time; engines
// of different threads are independent.
typedef struct ax_ocr ax_ocr;

// A word that an engine read. Its rectangle goes from (`left`, `top`) to (`right`, `bottom`)
// in the pixels of the area that was read, as Alyvix 3 has it before it adds the place of the
// area. `confidence` goes from 0 to 100. Its text is `text_size` bytes of UTF-8, without a
// closing zero, that start at `text_offset` in the text of all the words.
typedef struct ax_word {
    int left;
    int top;
    int right;
    int bottom;
    float confidence;
    size_t text_offset;
    size_t text_size;
} ax_word;

// Opens an engine with the `size` bytes of a Tesseract language file (`eng.traineddata`) and
// the name of its language ("eng"), and writes it to `ocr`. The bytes are copied. Tesseract
// and Leptonica write no message of their own, here or later: a failure is told only by the
// status and by `error`.
int ax_ocr_open(const uint8_t *language_data, size_t size, const char *language, ax_ocr **ocr,
                ax_error *error);

// Closes an engine and frees what it holds. NULL is accepted.
void ax_ocr_close(ax_ocr *ocr);

// Port of the reading of `TextManager._find_sub` (Alyvix 3, alyvix/core/engine/text.py): the
// words of the area, in the order Tesseract gives them. The area is made two times larger
// with cubic interpolation and read as one page; the rectangles are divided by two again.
// It reads only `bgr` of the screenshot. An area without pixels has no words.
//
// The words stay in the engine until its next reading. `word_count` gets their number and
// `text_size` the bytes of all their texts: the room `ax_ocr_copy_words` needs.
int ax_ocr_words(ax_ocr *ocr, const ax_screen *screen, const ax_rectangle *area,
                 size_t *word_count, size_t *text_size, ax_error *error);

// Copies the words of the last reading of the engine into `words`, and their texts into
// `text`. It refuses when there is less room than `ax_ocr_words` said, and then writes
// nothing.
int ax_ocr_copy_words(const ax_ocr *ocr, ax_word *words, size_t word_capacity, char *text,
                      size_t text_capacity, ax_error *error);

#ifdef __cplusplus
}
#endif

#endif
