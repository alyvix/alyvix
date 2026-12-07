// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The rules of the C interface of the search kernels, on a small picture made here: the
//! room for the results, the search area, and the arguments that are refused. What the
//! searches find on real screenshots is in `golden.rs`.

use std::ffi::c_int;
use std::ptr;

use alyvix_vision_sys::{
    AX_INVALID_ARGUMENT, AX_MESSAGE_SIZE, AX_OK, AxError, AxMatch, AxRectangle, AxScreen,
    AxTemplate, ax_find_rectangles, ax_match_template, ax_to_gray,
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

/// Looks for the mark and gives the status, the results that had room, the number found
/// and the text of the error.
fn find_mark(
    picture: &Picture,
    area: Option<AxRectangle>,
    capacity: usize,
) -> (c_int, Vec<AxMatch>, usize, String) {
    let screen = picture.screen();
    let pixels = picture.mark();
    let wanted = AxTemplate {
        bgr: pixels.as_ptr(),
        width: MARK as c_int,
        height: MARK as c_int,
    };
    let mut matches = vec![AxMatch::default(); capacity];
    let mut count = usize::MAX;
    let mut error = AxError {
        message: [0; AX_MESSAGE_SIZE],
    };
    // SAFETY: the screenshot and the template point to buffers of the sizes they say, the
    // area is null or valid for a read, `matches` has room for `capacity` results, and
    // `count` and `error` are valid for a write.
    let status = unsafe {
        ax_match_template(
            &raw const screen,
            area.as_ref().map_or(ptr::null(), ptr::from_ref),
            &raw const wanted,
            0.9,
            1,
            1.0,
            matches.as_mut_ptr(),
            capacity,
            &raw mut count,
            &raw mut error,
        )
    };
    let text = error
        .message
        .iter()
        .take_while(|&&byte| byte != 0)
        .map(|&byte| byte as u8)
        .collect();
    (
        status,
        matches,
        count,
        String::from_utf8(text).expect("the kernels write UTF-8"),
    )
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
