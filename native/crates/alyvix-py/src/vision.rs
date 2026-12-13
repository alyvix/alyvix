// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The vision of `alyvix-vision`: screenshots, the search of one component, the search of an
//! object, the reading of words and the contouring.
//!
//! Every search and reading releases the GIL while it runs. The search of an object takes it
//! again only to call the Python function that decides a text sub. A rectangle is a tuple
//! `(x, y, width, height)` in the pixels of the screenshot.

use std::sync::Arc;

use alyvix_vision::{Error, Group, MainComponent, Rectangle, Sub, SubComponent, TextReading};
use pyo3::create_exception;
use pyo3::exceptions::PyException;
use pyo3::prelude::*;
use zune_jpeg::JpegDecoder;
use zune_jpeg::zune_core::bytestream::ZCursor;
use zune_jpeg::zune_core::colorspace::ColorSpace;
use zune_jpeg::zune_core::options::DecoderOptions;

use crate::store::Picture;
use crate::with_kind;

create_exception!(
    alyvix._native,
    VisionError,
    PyException,
    "A search or a reading failed. `kind` says why; the message is for the technical log."
);

type Rect = (i32, i32, i32, i32);

fn vision_error(py: Python<'_>, error: &Error) -> PyErr {
    let kind = match error {
        Error::InvalidInput(_) => "invalid_input",
        Error::Kernel { .. } => "kernel_failed",
        Error::InvalidOutput { .. } => "invalid_output",
    };
    with_kind(py, VisionError::new_err(error.to_string()), kind)
}

fn rect(place: Rectangle) -> Rect {
    (place.x, place.y, place.width, place.height)
}

fn rectangle((x, y, width, height): Rect) -> Rectangle {
    Rectangle {
        x,
        y,
        width,
        height,
    }
}

/// A picture to search, with its gray form.
#[pyclass(module = "alyvix._native", frozen)]
pub struct Screenshot {
    screen: alyvix_vision::Screenshot,
    width: u32,
    height: u32,
}

#[pymethods]
impl Screenshot {
    /// The red, green, blue pixels of `picture` become the blue, green, red bytes that Alyvix 4
    /// searches, and the gray form is made.
    #[new]
    fn new(py: Python<'_>, picture: &Bound<'_, Picture>) -> PyResult<Self> {
        let picture = &picture.get().0;
        let (width, height) = (picture.width(), picture.height());
        py.detach(|| {
            let bgr = picture
                .pixels()
                .chunks_exact(3)
                .flat_map(|pixel| [pixel[2], pixel[1], pixel[0]])
                .collect();
            // A picture has at most 65 535 pixels on a side: the sides fit any `usize`.
            alyvix_vision::Screenshot::new(bgr, width as usize, height as usize)
        })
        .map(|screen| Self {
            screen,
            width,
            height,
        })
        .map_err(|error| vision_error(py, &error))
    }

    /// A frame of the browser screencast, which is a JPEG file, as a screenshot. A frame is
    /// not exact at sharp edges: it is searched only to learn when a picture changed.
    #[staticmethod]
    fn from_jpeg(py: Python<'_>, data: &[u8]) -> PyResult<Self> {
        let decoded = py.detach(|| {
            let options = DecoderOptions::default().jpeg_set_out_colorspace(ColorSpace::BGR);
            let mut decoder = JpegDecoder::new_with_options(ZCursor::new(data), options);
            let bgr = decoder.decode().map_err(|error| error.to_string())?;
            let info = decoder
                .info()
                .ok_or_else(|| "the frame has no size".to_owned())?;
            let (width, height) = (info.width, info.height);
            alyvix_vision::Screenshot::new(bgr, usize::from(width), usize::from(height))
                .map(|screen| Self {
                    screen,
                    width: u32::from(width),
                    height: u32::from(height),
                })
                .map_err(|error| error.to_string())
        });
        decoded.map_err(|reason| {
            let message = format!("the frame cannot be used: {reason}");
            with_kind(py, VisionError::new_err(message), "invalid_input")
        })
    }

    #[getter]
    fn width(&self) -> u32 {
        self.width
    }

    #[getter]
    fn height(&self) -> u32 {
        self.height
    }

    /// The pixels of `area` as a template.
    fn crop(&self, py: Python<'_>, area: Rect) -> PyResult<Template> {
        self.screen
            .crop(rectangle(area))
            .map(Template)
            .map_err(|error| vision_error(py, &error))
    }
}

/// A picture to look for, cut out of a screenshot.
#[pyclass(module = "alyvix._native", frozen)]
pub struct Template(alyvix_vision::Template);

/// The places of an image search with their scores, and the best score of the area.
type ImageFound = (Vec<(Rect, f64)>, Option<f64>);

/// An image component: the places where a template matches with at least `likelihood`, and
/// with about the same colours when `match_colors` is set.
#[pyclass(module = "alyvix._native", frozen)]
pub struct ImageSearch(alyvix_vision::ImageSearch);

#[pymethods]
impl ImageSearch {
    #[new]
    fn new(template: &Bound<'_, Template>, likelihood: f64, match_colors: bool) -> Self {
        Self(alyvix_vision::ImageSearch {
            template: template.get().0.clone(),
            likelihood,
            match_colors,
        })
    }

    /// The places in `area` (the whole screenshot without one) with their scores, in the
    /// order of Alyvix 4, and the best score of the area, also under `likelihood` (None when
    /// the area has none).
    fn find(
        &self,
        py: Python<'_>,
        screen: &Bound<'_, Screenshot>,
        area: Option<Rect>,
        scaling_factor: f64,
    ) -> PyResult<ImageFound> {
        let screen = &screen.get().screen;
        py.detach(|| self.0.find(screen, area.map(rectangle), scaling_factor))
            .map(|found| {
                let places = found
                    .matches
                    .into_iter()
                    .map(|found| (rect(found.place), found.score))
                    .collect();
                (places, found.best)
            })
            .map_err(|error| vision_error(py, &error))
    }
}

/// A rectangle component: closed outlines with a width and a height inside the limits.
#[pyclass(module = "alyvix._native", frozen)]
pub struct RectangleSearch(alyvix_vision::RectangleSearch);

#[pymethods]
impl RectangleSearch {
    #[new]
    fn new(min_width: i32, max_width: i32, min_height: i32, max_height: i32) -> Self {
        Self(alyvix_vision::RectangleSearch {
            min_width,
            max_width,
            min_height,
            max_height,
        })
    }

    /// The rectangles in `area` (the whole screenshot without one), in the order of Alyvix 4.
    fn find(
        &self,
        py: Python<'_>,
        screen: &Bound<'_, Screenshot>,
        area: Option<Rect>,
        scaling_factor: f64,
    ) -> PyResult<Vec<Rect>> {
        let screen = &screen.get().screen;
        py.detach(|| self.0.find(screen, area.map(rectangle), scaling_factor))
            .map(|found| found.into_iter().map(rect).collect())
            .map_err(|error| vision_error(py, &error))
    }
}

/// The data of one Tesseract language (`eng.traineddata`) with its name (`eng`).
#[pyclass(module = "alyvix._native", frozen)]
pub struct Language(alyvix_vision::Language);

#[pymethods]
impl Language {
    #[new]
    fn new(py: Python<'_>, name: &str, data: &[u8]) -> PyResult<Self> {
        alyvix_vision::Language::new(name, Arc::from(data))
            .map(Self)
            .map_err(|error| vision_error(py, &error))
    }
}

/// The region of a sub: `area` is `(dx, dy, width, height)` from the place of its main, and
/// `unlimited` says which sides (left, up, right, down) reach the border of the screenshot.
#[pyclass(module = "alyvix._native", frozen)]
pub struct Region(alyvix_vision::Region);

#[pymethods]
impl Region {
    #[new]
    fn new(area: Rect, unlimited: (bool, bool, bool, bool)) -> Self {
        let (dx, dy, width, height) = area;
        let (unlimited_left, unlimited_up, unlimited_right, unlimited_down) = unlimited;
        Self(alyvix_vision::Region {
            dx,
            dy,
            width,
            height,
            unlimited_left,
            unlimited_up,
            unlimited_right,
            unlimited_down,
        })
    }
}

/// A word that was read: its text, its rectangle from (`left`, `top`) to (`right`, `bottom`)
/// in the pixels of the area that was read, and the confidence of Tesseract.
#[pyclass(module = "alyvix._native", frozen, get_all)]
pub struct Word {
    text: String,
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
    confidence: f32,
}

impl From<&alyvix_vision::Word> for Word {
    fn from(word: &alyvix_vision::Word) -> Self {
        Self {
            text: word.text.clone(),
            left: word.left,
            top: word.top,
            right: word.right,
            bottom: word.bottom,
            confidence: word.confidence,
        }
    }
}

/// The words of `area`, which must be inside the screenshot, read with the engine that this
/// thread keeps for the language.
#[pyfunction]
pub fn read_words(
    py: Python<'_>,
    screen: &Bound<'_, Screenshot>,
    language: &Bound<'_, Language>,
    area: Rect,
) -> PyResult<Vec<Word>> {
    let (screen, language) = (&screen.get().screen, &language.get().0);
    py.detach(|| alyvix_vision::read_on_this_thread(language, screen, rectangle(area)))
        .map(|words| words.iter().map(Word::from).collect())
        .map_err(|error| vision_error(py, &error))
}

/// The boxes of pictures, of rectangles and of text that the contouring of Alyvix 4 sees, in
/// the pixels of the screenshot made smaller by `scaling_factor`.
#[pyfunction]
pub fn auto_contour(
    py: Python<'_>,
    screen: &Bound<'_, Screenshot>,
    scaling_factor: f64,
) -> PyResult<(Vec<Rect>, Vec<Rect>, Vec<Rect>)> {
    let screen = &screen.get().screen;
    let boxes = |found: Vec<Rectangle>| found.into_iter().map(rect).collect();
    py.detach(|| alyvix_vision::auto_contour(screen, scaling_factor))
        .map(|found| {
            (
                boxes(found.images),
                boxes(found.rectangles),
                boxes(found.texts),
            )
        })
        .map_err(|error| vision_error(py, &error))
}

#[derive(FromPyObject)]
pub enum MainOf<'py> {
    Image(Bound<'py, ImageSearch>),
    Rectangle(Bound<'py, RectangleSearch>),
}

#[derive(FromPyObject)]
pub enum SubOf<'py> {
    Image(Bound<'py, ImageSearch>),
    Rectangle(Bound<'py, RectangleSearch>),
    Text(Bound<'py, Language>),
}

type GroupOf<'py> = (MainOf<'py>, Vec<(Bound<'py, Region>, SubOf<'py>)>);

/// For each group, every place of its main with the place of each of its subs (None: not
/// found); when the object appeared, the position of the main of each group it appeared
/// with; and for each group the best score of its main and of each sub (None: not an image,
/// or never searched).
type ObjectFound = (
    Vec<Vec<(Rect, Vec<Option<Rect>>)>>,
    Option<Vec<usize>>,
    Vec<Vec<Option<f64>>>,
);

/// Why the search of an object stopped: the vision, or the function of a text sub.
enum Stopped {
    Vision(Error),
    Python(PyErr),
}

impl From<Error> for Stopped {
    fn from(error: Error) -> Self {
        Self::Vision(error)
    }
}

/// Calls the function that decides a text sub, with the GIL.
fn decide(read_text: &Py<PyAny>, reading: &TextReading<'_>) -> Result<Option<Rectangle>, Stopped> {
    Python::attach(|py| {
        let words: Vec<Word> = reading.words.iter().map(Word::from).collect();
        let arguments = (
            reading.group,
            reading.sub,
            rect(reading.region),
            reading.area.map(rect),
            words,
        );
        let answer = read_text.bind(py).call1(arguments)?;
        let place: Option<Rect> = answer.extract()?;
        Ok(place.map(rectangle))
    })
    .map_err(Stopped::Python)
}

/// Looks for an object, as `EngineManager.worker` of Alyvix 4 does for one screenshot.
/// `groups` are `(main, [(region, sub), ...])`; a main is an `ImageSearch` or a
/// `RectangleSearch`, a sub one of those or a `Language` (a text). For every reading of a text
/// sub, `read_text(group, sub, region, area, words)` answers with the place of the sub, or
/// None when the sub is not found; an exception it raises stops the search.
#[pyfunction]
pub fn find_object(
    py: Python<'_>,
    screen: &Bound<'_, Screenshot>,
    groups: Vec<GroupOf<'_>>,
    scaling_factor: f64,
    read_text: Py<PyAny>,
) -> PyResult<ObjectFound> {
    let groups: Vec<Group> = groups
        .into_iter()
        .map(|(main, subs)| Group {
            main: match main {
                MainOf::Image(search) => MainComponent::Image(search.get().0.clone()),
                MainOf::Rectangle(search) => MainComponent::Rectangle(search.get().0),
            },
            subs: subs
                .into_iter()
                .map(|(region, sub)| Sub {
                    region: region.get().0,
                    component: match sub {
                        SubOf::Image(search) => SubComponent::Image(search.get().0.clone()),
                        SubOf::Rectangle(search) => SubComponent::Rectangle(search.get().0),
                        SubOf::Text(language) => SubComponent::Text(language.get().0.clone()),
                    },
                })
                .collect(),
        })
        .collect();
    let screen = &screen.get().screen;
    let found = py
        .detach(|| {
            alyvix_vision::find_object(screen, &groups, scaling_factor, |reading| {
                decide(&read_text, reading)
            })
        })
        .map_err(|stopped| match stopped {
            Stopped::Vision(error) => vision_error(py, &error),
            Stopped::Python(error) => error,
        })?;
    let appeared = found.appeared().map(|mains| {
        mains
            .iter()
            .zip(&found.groups)
            .map(|(main, group)| {
                group
                    .iter()
                    .position(|other| std::ptr::eq(other, *main))
                    .unwrap_or_default()
            })
            .collect()
    });
    let groups = found
        .groups
        .iter()
        .map(|mains| {
            mains
                .iter()
                .map(|main| {
                    let subs = main.subs.iter().map(|sub| sub.map(rect)).collect();
                    (rect(main.place), subs)
                })
                .collect()
        })
        .collect();
    Ok((groups, appeared, found.scores))
}
