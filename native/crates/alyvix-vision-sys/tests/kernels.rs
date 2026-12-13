// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The rules of the C interface of the kernels, on a small picture made here: the room for
//! the results, the search area, and the arguments that are refused. What the kernels find
//! and read on real screenshots is in `tests/golden.rs` of the crate `alyvix-vision`.

use std::ffi::{CString, c_int};
use std::ptr;

use alyvix_vision_sys::{
    AX_INVALID_ARGUMENT, AX_MESSAGE_SIZE, AX_OK, AxContourParameters, AxError, AxMatch, AxOcr,
    AxRectangle, AxRectangleList, AxScreen, AxTemplate, ax_auto_contour, ax_find_rectangles,
    ax_match_template, ax_ocr_close, ax_ocr_copy_words, ax_ocr_open, ax_ocr_words, ax_to_gray,
};

const WIDTH: usize = 120;
const HEIGHT: usize = 80;
const MARK: usize = 12;
/// Where the same mark is drawn twice.
const PLACES: [(usize, usize); 2] = [(10, 10), (70, 40)];

/// A picture with a background that changes from pixel to pixel and two equal marks.
struct Picture {
    bgr: Vec<u8>,
    gray: Vec<u8>,
}

impl Picture {
    fn new() -> Self {
        let mut bgr = Vec::with_capacity(WIDTH * HEIGHT * 3);
        for y in 0..HEIGHT {
            for x in 0..WIDTH {
                let mark = PLACES.iter().find(|&&(left, top)| {
                    (left..left + MARK).contains(&x) && (top..top + MARK).contains(&y)
                });
                bgr.extend(match mark {
                    // A mark is a board of red and blue squares of three pixels.
                    Some(&(left, top)) if ((x - left) / 3 + (y - top) / 3) % 2 == 0 => [0, 0, 255],
                    Some(_) => [255, 0, 0],
                    None => [(x * 2) as u8, (y * 3) as u8, 200],
                });
            }
        }
        let mut gray = vec![0; WIDTH * HEIGHT];
        // SAFETY: `bgr` holds WIDTH x HEIGHT x 3 bytes and `gray` has room for WIDTH x HEIGHT.
        let status = unsafe {
            ax_to_gray(
                bgr.as_ptr(),
                WIDTH as c_int,
                HEIGHT as c_int,
                gray.as_mut_ptr(),
                ptr::null_mut(),
            )
        };
        assert_eq!(status, AX_OK);
        Self { bgr, gray }
    }

    fn screen(&self) -> AxScreen {
        AxScreen {
            bgr: self.bgr.as_ptr(),
            gray: self.gray.as_ptr(),
            width: WIDTH as c_int,
            height: HEIGHT as c_int,
        }
    }

    /// The pixels of the first mark.
    fn mark(&self) -> Vec<u8> {
        let (left, top) = PLACES[0];
        (top..top + MARK)
            .flat_map(|y| {
                let start = (y * WIDTH + left) * 3;
                self.bgr[start..start + MARK * 3].iter().copied()
            })
            .collect()
    }
}

/// What one call of `ax_match_template` gave.
struct Searched {
    status: c_int,
    /// The results that had room.
    matches: Vec<AxMatch>,
    count: usize,
    best: f64,
    /// The text of the error.
    reason: String,
}

/// Looks for the mark of `picture` in `screen` with at least `likelihood`.
fn search_mark(
    screen: &AxScreen,
    picture: &Picture,
    area: Option<AxRectangle>,
    likelihood: f64,
    capacity: usize,
) -> Searched {
    let pixels = picture.mark();
    let wanted = AxTemplate {
        bgr: pixels.as_ptr(),
        width: MARK as c_int,
        height: MARK as c_int,
    };
    let mut matches = vec![AxMatch::default(); capacity];
    let mut count = usize::MAX;
    let mut best = 0.0;
    let mut error = AxError {
        message: [0; AX_MESSAGE_SIZE],
    };
    // SAFETY: the screenshot and the template point to buffers of the sizes they say, the
    // area is null or valid for a read, `matches` has room for `capacity` results, and
    // `count`, `best` and `error` are valid for a write.
    let status = unsafe {
        ax_match_template(
            screen,
            area.as_ref().map_or(ptr::null(), ptr::from_ref),
            &raw const wanted,
            likelihood,
            1,
            1.0,
            matches.as_mut_ptr(),
            capacity,
            &raw mut count,
            &raw mut best,
            &raw mut error,
        )
    };
    let text = error
        .message
        .iter()
        .take_while(|&&byte| byte != 0)
        .map(|&byte| byte as u8)
        .collect();
    Searched {
        status,
        matches,
        count,
        best,
        reason: String::from_utf8(text).expect("the kernels write UTF-8"),
    }
}

/// Looks for the mark and gives the status, the results that had room, the number found
/// and the text of the error.
fn find_mark(
    picture: &Picture,
    area: Option<AxRectangle>,
    capacity: usize,
) -> (c_int, Vec<AxMatch>, usize, String) {
    let found = search_mark(&picture.screen(), picture, area, 0.9, capacity);
    (found.status, found.matches, found.count, found.reason)
}

fn place(found: &AxMatch) -> (usize, usize) {
    (found.x as usize, found.y as usize)
}

#[test]
fn both_marks_are_found_in_reading_order_with_a_full_score() {
    let (status, matches, count, _) = find_mark(&Picture::new(), None, 8);

    assert_eq!((status, count), (AX_OK, 2));
    assert_eq!([place(&matches[0]), place(&matches[1])], PLACES);
    for found in &matches[..2] {
        assert_eq!((found.width, found.height), (MARK as c_int, MARK as c_int));
        assert!((found.score - 1.0).abs() < 0.0001, "score {}", found.score);
    }
}

#[test]
fn without_room_the_number_found_is_still_given_and_nothing_is_written() {
    let picture = Picture::new();

    let (status, _, count, _) = find_mark(&picture, None, 0);
    assert_eq!((status, count), (AX_OK, 2));

    let (status, matches, count, _) = find_mark(&picture, None, 1);
    assert_eq!((status, count), (AX_OK, 2));
    assert_eq!(place(&matches[0]), PLACES[0]);
}

#[test]
fn only_the_search_area_is_read_and_places_are_those_of_the_whole_picture() {
    let right_half = AxRectangle {
        x: 60,
        y: 0,
        width: 60,
        height: 80,
    };

    let (status, matches, count, _) = find_mark(&Picture::new(), Some(right_half), 8);

    assert_eq!((status, count), (AX_OK, 1));
    assert_eq!(place(&matches[0]), PLACES[1]);
}

#[test]
fn an_area_as_large_as_the_template_finds_nothing_as_in_alyvix_4() {
    let (left, top) = PLACES[0];
    let exact = AxRectangle {
        x: left as c_int,
        y: top as c_int,
        width: MARK as c_int,
        height: MARK as c_int,
    };

    let (status, _, count, _) = find_mark(&Picture::new(), Some(exact), 8);

    assert_eq!((status, count), (AX_OK, 0));
}

#[test]
fn the_best_score_is_the_highest_value_found_or_not() {
    let picture = Picture::new();
    let screen = picture.screen();

    let found = search_mark(&screen, &picture, None, 0.9, 8);
    assert_eq!((found.status, found.count), (AX_OK, 2));
    assert!((found.best - 1.0).abs() < 0.0001, "best {}", found.best);

    // A likelihood that no place reaches: nothing is found, the best score is still given.
    let too_high = search_mark(&screen, &picture, None, 1.5, 8);
    assert_eq!((too_high.status, too_high.count), (AX_OK, 0));
    assert_eq!(too_high.best, found.best);

    // Between the two marks there is only the background: a score under the likelihood.
    let between = AxRectangle {
        x: 25,
        y: 0,
        width: 40,
        height: 38,
    };
    let under = search_mark(&screen, &picture, Some(between), 0.9, 8);
    assert_eq!((under.status, under.count), (AX_OK, 0));
    assert!(
        under.best.is_finite() && under.best < 0.9,
        "best {}",
        under.best
    );
}

#[test]
fn an_area_without_a_result_has_no_best_score() {
    let (left, top) = PLACES[0];
    let exact = AxRectangle {
        x: left as c_int,
        y: top as c_int,
        width: MARK as c_int,
        height: MARK as c_int,
    };
    let picture = Picture::new();

    let searched = search_mark(&picture.screen(), &picture, Some(exact), 0.9, 8);

    assert_eq!((searched.status, searched.count), (AX_OK, 0));
    assert!(searched.best.is_nan(), "best {}", searched.best);
}

#[test]
fn a_flat_picture_gives_no_score_that_is_not_finite() {
    let picture = Picture::new();
    let flat = vec![128; WIDTH * HEIGHT * 3];
    let screen = AxScreen {
        bgr: flat.as_ptr(),
        gray: flat.as_ptr(),
        width: WIDTH as c_int,
        height: HEIGHT as c_int,
    };

    let searched = search_mark(&screen, &picture, None, 0.9, 8);

    assert_eq!((searched.status, searched.count), (AX_OK, 0));
    assert!(
        searched.best.is_nan() || (-1.0..0.9).contains(&searched.best),
        "best {}",
        searched.best
    );
}

#[test]
fn an_area_that_leaves_the_picture_is_refused_with_a_reason() {
    let outside = AxRectangle {
        x: 100,
        y: 0,
        width: 21,
        height: 80,
    };

    let (status, _, count, reason) = find_mark(&Picture::new(), Some(outside), 8);

    assert_eq!((status, count), (AX_INVALID_ARGUMENT, 0));
    assert_eq!(reason, "the search area is not inside the screenshot");
}

#[test]
fn a_rectangle_search_without_a_screenshot_or_with_an_empty_area_is_refused() {
    let picture = Picture::new();
    let screen = picture.screen();
    let empty = AxRectangle {
        x: 5,
        y: 5,
        width: 0,
        height: 10,
    };
    let mut count = usize::MAX;
    let search = |screen: *const AxScreen, area: *const AxRectangle, count: *mut usize| {
        // SAFETY: the screenshot is null or points to buffers of the size it says, the area
        // is null or valid for a read, no result is written because there is no room, and
        // `count` is valid for a write.
        unsafe {
            ax_find_rectangles(
                screen,
                area,
                5,
                20,
                5,
                20,
                1.0,
                ptr::null_mut(),
                0,
                count,
                ptr::null_mut(),
            )
        }
    };

    assert_eq!(
        search(ptr::null(), ptr::null(), &raw mut count),
        AX_INVALID_ARGUMENT
    );
    assert_eq!(
        search(&raw const screen, &raw const empty, &raw mut count),
        AX_INVALID_ARGUMENT
    );
    assert_eq!(count, 0);
    // The whole picture is searched without an error; the marks have no closed outline of
    // that size that the test must know.
    assert_eq!(
        search(&raw const screen, ptr::null(), &raw mut count),
        AX_OK
    );
}

/// The values every caller of Alyvix 4 gives to `ContouringManager`.
const CONTOUR_PARAMETERS: AxContourParameters = AxContourParameters {
    canny_threshold1: 50.0,
    canny_threshold2: 75.0,
    canny_aperture_size: 3,
    hough_threshold: 10,
    hough_min_line_length: 30.0,
    hough_max_line_gap: 1.0,
    line_angle_tolerance: 0.0,
    ellipse_width: 2,
    ellipse_height: 2,
    text_roi_emptiness: 0.45,
    text_roi_proportion: 1.3,
    image_roi_emptiness: 0.1,
    vline_hw_proportion: 2.0,
    vline_w_maxsize: 10,
    hline_wh_proportion: 2.0,
    hline_h_maxsize: 10,
    rect_w_minsize: 5,
    rect_h_minsize: 5,
    rect_w_maxsize_01: 800,
    rect_h_maxsize_01: 100,
    rect_w_maxsize_02: 100,
    rect_h_maxsize_02: 800,
    rect_hw_proportion: 2.0,
    rect_hw_w_maxsize: 10,
    rect_wh_proportion: 2.0,
    rect_wh_h_maxsize: 10,
    hrect_proximity: 10,
    vrect_proximity: 10,
    vrect_others_proximity: 40,
    hrect_others_proximity: 80,
};

/// Contours the picture without room for boxes, and gives the status, the three counts and
/// the text of the error.
fn contour_without_room(
    picture: &Picture,
    scaling: f64,
    parameters: Option<&AxContourParameters>,
) -> (c_int, [usize; 3], String) {
    let screen = picture.screen();
    let mut lists = [(); 3].map(|()| AxRectangleList {
        boxes: ptr::null_mut(),
        capacity: 0,
        count: usize::MAX,
    });
    let [image, rect, text] = &mut lists;
    let mut error = AxError {
        message: [0; AX_MESSAGE_SIZE],
    };
    // SAFETY: the screenshot points to buffers of the size it says, the parameters are null
    // or valid for a read, the lists have no room so nothing is written through `boxes`, and
    // the lists and `error` are valid for a write.
    let status = unsafe {
        ax_auto_contour(
            &raw const screen,
            scaling,
            parameters.map_or(ptr::null(), ptr::from_ref),
            image,
            rect,
            text,
            &raw mut error,
        )
    };
    let reason = error
        .message
        .iter()
        .take_while(|&&byte| byte != 0)
        .map(|&byte| byte as u8)
        .collect();
    (
        status,
        lists.map(|list| list.count),
        String::from_utf8(reason).expect("the kernels write UTF-8"),
    )
}

#[test]
fn the_contouring_without_room_still_gives_the_number_of_boxes() {
    let (status, counts, _) = contour_without_room(&Picture::new(), 1.0, Some(&CONTOUR_PARAMETERS));

    assert_eq!(status, AX_OK);
    // The two marks are full of edges: they are seen as pictures or as text.
    assert!(counts[0] + counts[2] > 0, "no box in {counts:?}");
}

#[test]
fn the_contouring_refuses_missing_settings_and_a_scaling_that_is_not_positive() {
    let picture = Picture::new();

    let (status, counts, reason) = contour_without_room(&picture, 1.0, None);
    assert_eq!((status, counts), (AX_INVALID_ARGUMENT, [0; 3]));
    assert_eq!(reason, "the contour settings are missing");

    for scaling in [0.0, -1.0, f64::NAN, f64::INFINITY] {
        let (status, counts, reason) =
            contour_without_room(&picture, scaling, Some(&CONTOUR_PARAMETERS));
        assert_eq!((status, counts), (AX_INVALID_ARGUMENT, [0; 3]));
        assert_eq!(
            reason,
            "the scaling factor must be a number larger than zero"
        );
    }
}

fn reason(error: &AxError) -> String {
    let bytes = error
        .message
        .iter()
        .take_while(|&&byte| byte != 0)
        .map(|&byte| byte as u8)
        .collect();
    String::from_utf8(bytes).expect("the kernels write UTF-8")
}

#[test]
fn an_engine_is_not_opened_without_language_data_or_a_language() {
    let english = CString::new("eng").expect("a name without a zero byte");
    let no_name = CString::new("").expect("a name without a zero byte");
    let data = [7u8; 16];
    for (bytes, size, language, wanted) in [
        (
            ptr::null(),
            data.len(),
            &english,
            "the language data is missing or too large",
        ),
        (
            data.as_ptr(),
            0,
            &english,
            "the language data is missing or too large",
        ),
        (
            data.as_ptr(),
            data.len(),
            &no_name,
            "the language is missing",
        ),
    ] {
        // A value that is not null, to see that the kernel writes null on a failure. It is
        // never read as an engine.
        let mut engine = ptr::dangling_mut::<AxOcr>();
        let mut error = AxError {
            message: [0; AX_MESSAGE_SIZE],
        };
        // SAFETY: `bytes` is null or holds `size` bytes, `language` is zero-terminated, and
        // `engine` and `error` are valid for a write.
        let status = unsafe {
            ax_ocr_open(
                bytes,
                size,
                language.as_ptr(),
                &raw mut engine,
                &raw mut error,
            )
        };

        assert_eq!(status, AX_INVALID_ARGUMENT);
        assert!(engine.is_null());
        assert_eq!(reason(&error), wanted);
    }
}

#[test]
fn a_reading_without_an_engine_is_refused_and_closing_nothing_is_accepted() {
    let picture = Picture::new();
    let screen = picture.screen();
    let (mut word_count, mut text_size) = (usize::MAX, usize::MAX);
    let mut error = AxError {
        message: [0; AX_MESSAGE_SIZE],
    };
    // SAFETY: the kernel accepts a null engine, the screenshot points to buffers of the size
    // it says, and the sizes and `error` are valid for a write.
    let status = unsafe {
        ax_ocr_words(
            ptr::null_mut(),
            &raw const screen,
            ptr::null(),
            &raw mut word_count,
            &raw mut text_size,
            &raw mut error,
        )
    };
    assert_eq!(status, AX_INVALID_ARGUMENT);
    assert_eq!((word_count, text_size), (0, 0));
    assert_eq!(reason(&error), "the engine is missing");

    // SAFETY: the kernel accepts a null engine and, without room, null buffers.
    let status = unsafe {
        ax_ocr_copy_words(
            ptr::null(),
            ptr::null_mut(),
            0,
            ptr::null_mut(),
            0,
            ptr::null_mut(),
        )
    };
    assert_eq!(status, AX_INVALID_ARGUMENT);

    // SAFETY: the kernel accepts null.
    unsafe { ax_ocr_close(ptr::null_mut()) };
}
