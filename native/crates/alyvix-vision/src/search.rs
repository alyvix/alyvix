// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The search of one component, and the contouring of a whole screenshot.

use std::ffi::c_int;
use std::ptr;

use alyvix_vision_sys::{
    AxError, AxMatch, AxRectangle, AxRectangleList, AxTemplate, ax_auto_contour,
    ax_find_rectangles, ax_match_template,
};

use crate::{Error, Rectangle, Screenshot, Template, checked, no_error};

pub use alyvix_vision_sys::AxContourParameters as ContourParameters;

/// Room for the results of the first call of a search; a search that finds more is called
/// again with the room it asked for.
const FIRST_ROOM: usize = 16;

/// The values every caller of Alyvix 3 gives to `ContouringManager` (the editor in
/// `alyvix/ide/server/views`, the text search in `alyvix/core/engine/text.py`). Only the
/// scaling factor changes from one call to another.
pub const CONTOUR_PARAMETERS: ContourParameters = ContourParameters {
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

/// A place where a template was found, with the value of the comparison (1 is the same
/// picture).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Match {
    pub place: Rectangle,
    pub score: f64,
}

/// What one [`ImageSearch::find`] gave: the places, and the highest value of the comparison in
/// the area, also under the likelihood and before the colours are compared (None when the
/// area is not larger than the template, or when no value is finite).
#[derive(Debug, Clone, PartialEq)]
pub struct ImageFound {
    pub matches: Vec<Match>,
    pub best: Option<f64>,
}

/// An image component: the places where a template matches with at least `likelihood` and,
/// when `match_colors` is set, also has about the same colours.
#[derive(Clone)]
pub struct ImageSearch {
    pub template: Template,
    pub likelihood: f64,
    pub match_colors: bool,
}

impl ImageSearch {
    /// Port of `ImageManager.find` (Alyvix 3): the places in `area` (the whole screenshot
    /// without one), in the order of Alyvix 3, with the best score of the area.
    /// `scaling_factor` is the scaling of the screen (1 for 100 %).
    pub fn find(
        &self,
        screen: &Screenshot,
        area: Option<Rectangle>,
        scaling_factor: f64,
    ) -> Result<ImageFound, Error> {
        let kernel_screen = screen.as_kernel();
        let area = area.map(Rectangle::to_kernel);
        let wanted = AxTemplate {
            bgr: self.template.bgr.as_ptr(),
            width: self.template.width,
            height: self.template.height,
        };
        let mut best = f64::NAN;
        let found = collect(
            "ax_match_template",
            |matches: *mut AxMatch, capacity, count, error| {
                // SAFETY: the screenshot and the template point to buffers of the sizes they say,
                // the area is null or valid for a read, `matches` has room for `capacity` results,
                // and `count`, `best` and `error` are valid for a write.
                unsafe {
                    ax_match_template(
                        &raw const kernel_screen,
                        area.as_ref().map_or(ptr::null(), ptr::from_ref),
                        &raw const wanted,
                        self.likelihood,
                        c_int::from(self.match_colors),
                        scaling_factor,
                        matches,
                        capacity,
                        count,
                        &raw mut best,
                        error,
                    )
                }
            },
        )?;
        let matches = found
            .iter()
            .map(|found| Match {
                place: Rectangle {
                    x: found.x,
                    y: found.y,
                    width: found.width,
                    height: found.height,
                },
                score: found.score,
            })
            .collect();
        Ok(ImageFound {
            matches,
            best: (!best.is_nan()).then_some(best),
        })
    }
}

/// A rectangle component: closed outlines whose bounding rectangle has a width and a height
/// inside the limits.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RectangleSearch {
    pub min_width: i32,
    pub max_width: i32,
    pub min_height: i32,
    pub max_height: i32,
}

impl RectangleSearch {
    /// Port of `RectangleManager.find` (Alyvix 3): the rectangles in `area` (the whole
    /// screenshot without one), in the order of Alyvix 3.
    pub fn find(
        &self,
        screen: &Screenshot,
        area: Option<Rectangle>,
        scaling_factor: f64,
    ) -> Result<Vec<Rectangle>, Error> {
        let kernel_screen = screen.as_kernel();
        let area = area.map(Rectangle::to_kernel);
        let found = collect(
            "ax_find_rectangles",
            |rectangles: *mut AxRectangle, capacity, count, error| {
                // SAFETY: the screenshot points to buffers of the size it says, the area is
                // null or valid for a read, `rectangles` has room for `capacity` results, and
                // `count` and `error` are valid for a write.
                unsafe {
                    ax_find_rectangles(
                        &raw const kernel_screen,
                        area.as_ref().map_or(ptr::null(), ptr::from_ref),
                        self.min_width,
                        self.max_width,
                        self.min_height,
                        self.max_height,
                        scaling_factor,
                        rectangles,
                        capacity,
                        count,
                        error,
                    )
                }
            },
        )?;
        Ok(found.into_iter().map(Rectangle::from).collect())
    }
}

/// The boxes that the contouring sees in a screenshot, each kind in the order of Alyvix 3.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Contours {
    pub images: Vec<Rectangle>,
    pub rectangles: Vec<Rectangle>,
    pub texts: Vec<Rectangle>,
}

/// Port of `ContouringManager.auto_contouring` (Alyvix 3) with [`CONTOUR_PARAMETERS`]: the
/// boxes of pictures, of rectangles and of text in the whole screenshot. The screenshot is
/// first made smaller by `scaling_factor`, and the boxes are in the pixels of that smaller
/// picture, as Alyvix 3 gives them to the editor.
pub fn auto_contour(screen: &Screenshot, scaling_factor: f64) -> Result<Contours, Error> {
    let kernel_screen = screen.as_kernel();
    let mut room = [FIRST_ROOM; 3];
    loop {
        let mut found = room.map(|capacity| vec![AxRectangle::default(); capacity]);
        let mut lists = found.each_mut().map(|boxes| AxRectangleList {
            boxes: boxes.as_mut_ptr(),
            capacity: boxes.len(),
            count: 0,
        });
        let [images, rectangles, texts] = &mut lists;
        let mut error = no_error();
        // SAFETY: the screenshot points to buffers of the size it says, each list points to
        // room for `capacity` rectangles, and the parameters, the lists and `error` are valid
        // for the call.
        let status = unsafe {
            ax_auto_contour(
                &raw const kernel_screen,
                scaling_factor,
                &CONTOUR_PARAMETERS,
                images,
                rectangles,
                texts,
                &raw mut error,
            )
        };
        checked("ax_auto_contour", status, &error)?;
        let counts = lists.map(|list| list.count);
        if counts.iter().zip(&room).all(|(count, room)| count <= room) {
            let [images, rectangles, texts] = found;
            let [image_count, rectangle_count, text_count] = counts;
            let boxes = |list: Vec<AxRectangle>, count: usize| {
                list.into_iter().take(count).map(Rectangle::from).collect()
            };
            return Ok(Contours {
                images: boxes(images, image_count),
                rectangles: boxes(rectangles, rectangle_count),
                texts: boxes(texts, text_count),
            });
        }
        room = counts;
    }
}

/// Calls a search that writes as many results as it has room for and always gives the number
/// it found, again with more room until every result is written.
fn collect<T: Clone + Default>(
    kernel: &'static str,
    mut search: impl FnMut(*mut T, usize, &mut usize, &mut AxError) -> c_int,
) -> Result<Vec<T>, Error> {
    let mut results = vec![T::default(); FIRST_ROOM];
    loop {
        let mut count = 0;
        let mut error = no_error();
        let status = search(results.as_mut_ptr(), results.len(), &mut count, &mut error);
        checked(kernel, status, &error)?;
        if count <= results.len() {
            results.truncate(count);
            return Ok(results);
        }
        results.resize(count, T::default());
    }
}
