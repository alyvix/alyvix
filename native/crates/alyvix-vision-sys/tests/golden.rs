// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The image, rectangle, text and contouring kernels against the golden corpus.
//!
//! The corpus (`tools/golden/corpus`) holds screenshots, definitions in the object format of
//! Alyvix 4, and what the Alyvix 4 engine found for every definition on every screenshot.
//! Here the main component of every group is searched with the kernels on the whole
//! screenshot, as Alyvix 4 does, and the places must be the same, in the same order. Then
//! every image and rectangle sub is searched in its region around each main, and its first
//! place must be the one Alyvix 4 kept. The area of every text sub is read with the OCR
//! kernel: the words must be the text Alyvix 4 read, and its place must come from their
//! rectangles. The patterns on the words and the decision "appeared" are checked where the
//! code that produces them is.
//!
//! The corpus also holds the boxes that the contouring of Alyvix 4 sees on every screenshot
//! with each parameter set (`expected_contours.json`): the contouring kernel must give the
//! same boxes, in the same order.

use std::collections::HashMap;
use std::ffi::{CString, c_char, c_int};
use std::fs::{self, File};
use std::io::BufReader;
use std::path::{Path, PathBuf};
use std::ptr;

use alyvix_vision_sys::{
    AX_INVALID_ARGUMENT, AX_MESSAGE_SIZE, AX_OK, AxContourParameters, AxError, AxMatch, AxOcr,
    AxRectangle, AxRectangleList, AxScreen, AxTemplate, AxWord, ax_auto_contour,
    ax_find_rectangles, ax_match_template, ax_ocr_close, ax_ocr_copy_words, ax_ocr_open,
    ax_ocr_words, ax_to_gray,
};
use serde_json::Value;

/// Scores are equal within this distance: Alyvix 4 itself does not give the same last
/// digits on two machines.
const SCORE_TOLERANCE: f64 = 0.0001;

/// A decoded screenshot: blue, green, red bytes, and its gray form made by the kernel.
struct Screen {
    width: usize,
    height: usize,
    bgr: Vec<u8>,
    gray: Vec<u8>,
}

impl Screen {
    fn read(path: &Path) -> Self {
        let file =
            File::open(path).unwrap_or_else(|problem| panic!("{}: {problem}", path.display()));
        let mut decoder = png::Decoder::new(BufReader::new(file));
        // Palettes and small bit depths become 8 bit samples, 16 bit samples lose their low
        // byte: what OpenCV does when it reads a colour picture.
        decoder.set_transformations(png::Transformations::EXPAND | png::Transformations::STRIP_16);
        let mut reader = decoder.read_info().expect("a PNG header");
        let mut pixels = vec![0; reader.output_buffer_size().expect("a picture that fits")];
        let frame = reader.next_frame(&mut pixels).expect("PNG pixels");
        let samples = frame.color_type.samples();
        let bgr: Vec<u8> = pixels[..frame.buffer_size()]
            .chunks_exact(samples)
            .flat_map(|pixel| match samples {
                // Gray, with or without transparency.
                1 | 2 => [pixel[0], pixel[0], pixel[0]],
                // Red, green, blue, with or without transparency.
                _ => [pixel[2], pixel[1], pixel[0]],
            })
            .collect();
        let (width, height) = (frame.width as usize, frame.height as usize);
        let mut gray = vec![0; width * height];
        let mut error = no_error();
        // SAFETY: `bgr` holds width x height x 3 bytes and `gray` has room for width x height.
        let status = unsafe {
            ax_to_gray(
                bgr.as_ptr(),
                to_c(width),
                to_c(height),
                gray.as_mut_ptr(),
                &raw mut error,
            )
        };
        assert_eq!(status, AX_OK, "{}", message(&error));
        Self {
            width,
            height,
            bgr,
            gray,
        }
    }

    fn as_kernel(&self) -> AxScreen {
        AxScreen {
            bgr: self.bgr.as_ptr(),
            gray: self.gray.as_ptr(),
            width: to_c(self.width),
            height: to_c(self.height),
        }
    }

    /// The pixels of a box, as a picture of its own.
    fn crop(&self, x: usize, y: usize, width: usize, height: usize) -> Vec<u8> {
        (y..y + height)
            .flat_map(|row| {
                let start = (row * self.width + x) * 3;
                self.bgr[start..start + width * 3].iter().copied()
            })
            .collect()
    }
}

fn to_c(number: usize) -> c_int {
    c_int::try_from(number).expect("a size of a screenshot")
}

fn no_error() -> AxError {
    AxError {
        message: [0; AX_MESSAGE_SIZE],
    }
}

fn message(error: &AxError) -> String {
    let bytes = error
        .message
        .iter()
        .take_while(|&&byte| byte != 0)
        .map(|&byte| byte as u8)
        .collect();
    String::from_utf8(bytes).expect("the kernels write UTF-8")
}

fn integer(value: &Value) -> i64 {
    value
        .as_i64()
        .unwrap_or_else(|| panic!("{value} is not a whole number"))
}

/// Calls a search with room for `capacity` results, and again when more were found.
fn collect<T: Clone + Default>(search: impl Fn(*mut T, usize, *mut usize) -> c_int) -> Vec<T> {
    let mut results = vec![T::default(); 16];
    loop {
        let mut count = 0;
        assert_eq!(
            search(results.as_mut_ptr(), results.len(), &raw mut count),
            AX_OK
        );
        if count <= results.len() {
            results.truncate(count);
            return results;
        }
        results.resize(count, T::default());
    }
}

/// A word that the OCR kernel read: its rectangle in the area that was read, from
/// (`left`, `top`) to (`right`, `bottom`), and its text.
struct Word {
    left: i64,
    top: i64,
    right: i64,
    bottom: i64,
    text: String,
}

/// An OCR engine with the English language data of the package. One engine reads the whole
/// corpus, as one engine reads many screenshots in a session; Alyvix 4 opens a new one for
/// every reading, and the results must be the same.
struct Ocr(*mut AxOcr);

impl Ocr {
    fn open() -> Self {
        let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../../../alyvix/ocr/tessdata/eng.traineddata");
        let data =
            fs::read(&path).unwrap_or_else(|problem| panic!("{}: {problem}", path.display()));
        let language = CString::new("eng").expect("a name without a zero byte");
        let mut engine = ptr::null_mut();
        let mut error = no_error();
        // SAFETY: `data` holds the bytes it says, `language` is zero-terminated, and `engine`
        // and `error` are valid for a write.
        let status = unsafe {
            ax_ocr_open(
                data.as_ptr(),
                data.len(),
                language.as_ptr(),
                &raw mut engine,
                &raw mut error,
            )
        };
        assert_eq!(status, AX_OK, "{}", message(&error));
        Self(engine)
    }

    /// The words of an area of a screenshot, in the order Tesseract gives them.
    fn words(&self, screen: &Screen, area: &AxRectangle) -> Vec<Word> {
        let kernel_screen = screen.as_kernel();
        let (mut word_count, mut text_size) = (0, 0);
        let mut error = no_error();
        // SAFETY: the engine is open and used by this thread only, the screenshot points to
        // buffers of the size it says, and the other pointers are valid for the call.
        let status = unsafe {
            ax_ocr_words(
                self.0,
                &raw const kernel_screen,
                area,
                &raw mut word_count,
                &raw mut text_size,
                &raw mut error,
            )
        };
        assert_eq!(status, AX_OK, "{}", message(&error));
        let mut words = vec![AxWord::default(); word_count];
        let mut text = vec![0u8; text_size];
        if word_count > 0 {
            // SAFETY: the buffers are valid for the room that is said, one word too little.
            let status = unsafe {
                ax_ocr_copy_words(
                    self.0,
                    words.as_mut_ptr(),
                    word_count - 1,
                    text.as_mut_ptr().cast::<c_char>(),
                    text.len(),
                    ptr::null_mut(),
                )
            };
            assert_eq!(status, AX_INVALID_ARGUMENT, "less room than the words need");
            assert_eq!(
                words[0],
                AxWord::default(),
                "nothing is written without room"
            );
        }
        // SAFETY: `words` and `text` have the room the reading asked for.
        let status = unsafe {
            ax_ocr_copy_words(
                self.0,
                words.as_mut_ptr(),
                words.len(),
                text.as_mut_ptr().cast::<c_char>(),
                text.len(),
                &raw mut error,
            )
        };
        assert_eq!(status, AX_OK, "{}", message(&error));
        words
            .iter()
            .map(|word| Word {
                left: i64::from(word.left),
                top: i64::from(word.top),
                right: i64::from(word.right),
                bottom: i64::from(word.bottom),
                text: String::from_utf8(
                    text[word.text_offset..word.text_offset + word.text_size].to_vec(),
                )
                .expect("Tesseract gives UTF-8"),
            })
            .collect()
    }
}

impl Drop for Ocr {
    fn drop(&mut self) {
        // SAFETY: the engine was opened by `ax_ocr_open` and is not used after this.
        unsafe { ax_ocr_close(self.0) };
    }
}

/// Why the words of a text sub are not what Alyvix 4 kept for it, or None when they are.
///
/// The text is the one of `TextManager._find_sub`: every word after a space, with the long
/// dash as a minus, without the spaces at the ends. The place is checked as far as it can be
/// without the patterns of Alyvix 4: for a pattern it is the rectangle of one of the words,
/// and for a reading without a pattern it is the rectangle around the words, by the rule of
/// Alyvix 4 that leaves out a word that reaches the corner of the region.
fn text_difference(
    detection: &Value,
    roi: &Value,
    main: (i64, i64),
    area: Option<AxRectangle>,
    words: &[Word],
    wanted: &Value,
) -> Option<String> {
    let text = words
        .iter()
        .map(|word| word.text.replace('\u{2014}', "-"))
        .collect::<Vec<_>>()
        .join(" ");
    let text = text.trim();
    if wanted["scraped_text"].as_str() != Some(text) {
        return Some(format!("read {text:?}"));
    }
    let place = place_of(wanted);
    let Some(area) = area else {
        return (place != (0, 0, 0, 0)).then(|| "nothing can be read there".to_owned());
    };
    let (offset_x, offset_y) = (i64::from(area.x), i64::from(area.y));
    let features = &detection["features"];
    if features["type"] == "detect" && features["detection"] == "regex" {
        let is_a_word = words.iter().any(|word| {
            place
                == (
                    offset_x + word.left,
                    offset_y + word.top,
                    word.right - word.left,
                    word.bottom - word.top,
                )
        });
        return (place != (0, 0, 0, 0) && !is_a_word)
            .then(|| "its place is not the rectangle of a word".to_owned());
    }
    let around = if words.is_empty() {
        (0, 0, 0, 0)
    } else {
        let (roi_x, roi_y) = (
            main.0 + integer(&roi["main_dx"]),
            main.1 + integer(&roi["main_dy"]),
        );
        let (roi_width, roi_height) = (integer(&roi["width"]), integer(&roi["height"]));
        let (mut x1, mut y1, mut x2, mut y2) = (999_999_999, 999_999_999, 0, 0);
        for word in words {
            if word.right + 5 > roi_width
                && word.bottom + 5 > roi_height
                && word.left - 5 < roi_x
                && word.top - 5 < roi_y
            {
                continue;
            }
            x1 = x1.min(word.left);
            y1 = y1.min(word.top);
            x2 = x2.max(word.right);
            y2 = y2.max(word.bottom);
        }
        (offset_x + x1, offset_y + y1, x2 - x1, y2 - y1)
    };
    (place != around).then(|| format!("the rectangle around the words is {around:?}"))
}

/// A place that was found: `(x, y, width, height)`, and the score of an image.
type Found = ((i64, i64, i64, i64), Option<f64>);

/// What the kernels find for one component. `template` is the box of an image component on
/// the screenshot it was drawn on; `area` is the region of a sub component, None for a main.
fn search(
    detection: &Value,
    template: (i64, i64, i64, i64),
    drawn_on: &Screen,
    screen: &Screen,
    area: Option<AxRectangle>,
    scaling: f64,
) -> Vec<Found> {
    let features = &detection["features"];
    let kernel_screen = screen.as_kernel();
    let area = area.as_ref().map_or(ptr::null(), ptr::from_ref);
    match detection["type"].as_str() {
        Some("image") => {
            let side = |number: i64| usize::try_from(number).expect("a box inside the picture");
            let (width, height) = (side(template.2), side(template.3));
            let pixels = drawn_on.crop(side(template.0), side(template.1), width, height);
            let wanted = AxTemplate {
                bgr: pixels.as_ptr(),
                width: to_c(width),
                height: to_c(height),
            };
            let likelihood = features["likelihood"].as_f64().expect("a likelihood");
            let colours = c_int::from(features["colors"].as_bool().expect("the colour choice"));
            let found: Vec<AxMatch> = collect(|matches, capacity, count| {
                // SAFETY: the screenshot and the template point to buffers of the sizes they
                // say, the area is null or valid for a read, `matches` has room for
                // `capacity` results, and `count` is valid for a write. No error text is
                // asked.
                unsafe {
                    ax_match_template(
                        &raw const kernel_screen,
                        area,
                        &raw const wanted,
                        likelihood,
                        colours,
                        scaling,
                        matches,
                        capacity,
                        count,
                        ptr::null_mut(),
                    )
                }
            });
            found
                .iter()
                .map(|place| {
                    let position = (place.x, place.y, place.width, place.height);
                    (as_wide(position), Some(place.score))
                })
                .collect()
        }
        Some("rectangle") => {
            let limit = |side: &str, end: &str| {
                c_int::try_from(integer(&features[side][end])).expect("a limit of a size")
            };
            let found: Vec<AxRectangle> = collect(|rectangles, capacity, count| {
                // SAFETY: the screenshot points to buffers of the size it says, the area is
                // null or valid for a read, `rectangles` has room for `capacity` results, and
                // `count` is valid for a write. No error text is asked.
                unsafe {
                    ax_find_rectangles(
                        &raw const kernel_screen,
                        area,
                        limit("width", "min"),
                        limit("width", "max"),
                        limit("height", "min"),
                        limit("height", "max"),
                        scaling,
                        rectangles,
                        capacity,
                        count,
                        ptr::null_mut(),
                    )
                }
            });
            found
                .iter()
                .map(|place| (as_wide((place.x, place.y, place.width, place.height)), None))
                .collect()
        }
        other => panic!("a component cannot be {other:?} here"),
    }
}

fn as_wide(place: (c_int, c_int, c_int, c_int)) -> (i64, i64, i64, i64) {
    (
        i64::from(place.0),
        i64::from(place.1),
        i64::from(place.2),
        i64::from(place.3),
    )
}

/// The part of the screenshot where Alyvix 4 looks for a sub component of a main that was
/// found at `main`: the region drawn for the sub, moved with the main, without limit on the
/// sides that say so, and cut to the screenshot. None when nothing is left of it.
fn region(roi: &Value, main: (i64, i64), screen: &Screen) -> Option<AxRectangle> {
    let unlimited = |side: &str| roi[format!("unlimited_{side}")].as_bool() == Some(true);
    let (width, height) = (screen.width as i64, screen.height as i64);
    let left = main.0 + integer(&roi["main_dx"]);
    let top = main.1 + integer(&roi["main_dy"]);
    let right = left + integer(&roi["width"]);
    let bottom = top + integer(&roi["height"]);
    let x1 = if unlimited("left") { 0 } else { left }.clamp(0, width);
    let x2 = if unlimited("right") { width } else { right }.clamp(0, width);
    let y1 = if unlimited("up") { 0 } else { top }.clamp(0, height);
    let y2 = if unlimited("down") { height } else { bottom }.clamp(0, height);
    let side = |number: i64| c_int::try_from(number).expect("a place of a screenshot");
    (x2 > x1 && y2 > y1).then(|| AxRectangle {
        x: side(x1),
        y: side(y1),
        width: side(x2 - x1),
        height: side(y2 - y1),
    })
}

fn place_of(component: &Value) -> (i64, i64, i64, i64) {
    (
        integer(&component["x"]),
        integer(&component["y"]),
        integer(&component["width"]),
        integer(&component["height"]),
    )
}

fn is_filled(component: &Value) -> bool {
    component
        .as_object()
        .is_some_and(|fields| !fields.is_empty())
}

fn read_json(path: &Path) -> Value {
    let text =
        fs::read_to_string(path).unwrap_or_else(|problem| panic!("{}: {problem}", path.display()));
    serde_json::from_str(&text).unwrap_or_else(|problem| panic!("{}: {problem}", path.display()))
}

/// Every screenshot of a corpus, by file name.
fn read_screens(corpus: &Path) -> HashMap<String, Screen> {
    let mut screens = HashMap::new();
    for entry in fs::read_dir(corpus.join("screens")).expect("the folder of the screenshots") {
        let path = entry.expect("a file of the folder").path();
        let name = path
            .file_name()
            .and_then(|name| name.to_str())
            .expect("a file name")
            .to_owned();
        screens.insert(name, Screen::read(&path));
    }
    screens
}

/// Compares the components of a corpus with what Alyvix 4 found: every main on the whole
/// screenshot, and every sub in its region around each main. Gives the number of searches
/// and of readings that were compared.
fn check(corpus: &Path) -> (usize, usize) {
    let ocr = Ocr::open();
    let definitions = read_json(&corpus.join("definitions.json"));
    let expected = read_json(&corpus.join("expected.json"));
    // "1280*800@100": the scaling is the percentage after the at sign.
    let resolution = definitions["resolution"].as_str().expect("a resolution");
    let percent: f64 = resolution
        .split('@')
        .nth(1)
        .and_then(|text| text.parse().ok())
        .expect("a scaling");
    let scaling = percent / 100.0;

    let screens = read_screens(corpus);

    let definitions: HashMap<&str, &Value> = definitions["definitions"]
        .as_array()
        .expect("the definitions")
        .iter()
        .map(|definition| (definition["id"].as_str().expect("a name"), definition))
        .collect();
    let mut compared = 0;
    let mut read = 0;
    let mut differences = Vec::new();
    for result in expected["results"].as_array().expect("the results") {
        let name = result["definition"].as_str().expect("a name");
        let screen_name = result["screen"].as_str().expect("a screenshot name");
        let screen = &screens[screen_name];
        let definition = definitions[name];
        let drawn_on = &screens[definition["screen"].as_str().expect("a screenshot name")];
        let groups = definition["object"]["components"]["groups"]
            .as_array()
            .expect("the groups");
        for (number, group) in groups.iter().enumerate() {
            let main = &group["main"];
            if !is_filled(main) {
                continue;
            }
            let (roi, selection) = (&main["visuals"]["roi"], &main["visuals"]["selection"]);
            let drawn = (
                integer(&roi["screen_x"]) + integer(&selection["roi_dx"]),
                integer(&roi["screen_y"]) + integer(&selection["roi_dy"]),
                integer(&selection["width"]),
                integer(&selection["height"]),
            );
            let found = search(&main["detection"], drawn, drawn_on, screen, None, scaling);
            let wanted: Vec<&Value> = result["matches"]
                .as_array()
                .expect("the matches")
                .iter()
                .filter(|found| found["group"].as_u64() == Some(number as u64))
                .collect();
            compared += 1;
            let same = found.len() == wanted.len()
                && found.iter().zip(&wanted).all(|(found, wanted)| {
                    let score_is_near = match (found.1, wanted["main"]["score"].as_f64()) {
                        (Some(found), Some(wanted)) => (found - wanted).abs() <= SCORE_TOLERANCE,
                        // A rectangle, or a place where the tool could not read the score.
                        _ => true,
                    };
                    found.0 == place_of(&wanted["main"]) && score_is_near
                });
            if !same {
                let mains: Vec<&Value> = wanted.iter().map(|found| &found["main"]).collect();
                differences.push(format!(
                    "{name}, group {number}, on {screen_name}: found {found:?}, Alyvix 4 found {mains:?}"
                ));
                continue;
            }

            // The subs, around every main that Alyvix 4 found. Alyvix 4 keeps the first
            // place of each sub.
            let subs = group["subs"].as_array().expect("the subs");
            for (wanted, (place, _)) in wanted.iter().zip(&found) {
                for (index, sub) in subs.iter().enumerate().filter(|(_, sub)| is_filled(sub)) {
                    let detection = &sub["detection"];
                    let (roi, selection) = (&sub["visuals"]["roi"], &sub["visuals"]["selection"]);
                    if detection["type"] == "text" {
                        let kept = wanted["subs"]
                            .as_array()
                            .expect("the subs that were found")
                            .iter()
                            .find(|found| {
                                found["index_in_group"].as_u64() == Some(index as u64 + 1)
                            });
                        // Alyvix 4 keeps no result for some readings that find no number.
                        let Some(kept) = kept else { continue };
                        let area = region(roi, (place.0, place.1), screen);
                        let words = area.map_or_else(Vec::new, |area| ocr.words(screen, &area));
                        read += 1;
                        let main = (place.0, place.1);
                        if let Some(difference) =
                            text_difference(detection, roi, main, area, &words, kept)
                        {
                            differences.push(format!(
                                "{name}, group {number}, text sub {} of the main at {place:?}, on {screen_name}: {difference}, Alyvix 4 kept {kept}",
                                index + 1
                            ));
                        }
                        continue;
                    }
                    let drawn = (
                        drawn.0 + integer(&roi["main_dx"]) + integer(&selection["roi_dx"]),
                        drawn.1 + integer(&roi["main_dy"]) + integer(&selection["roi_dy"]),
                        integer(&selection["width"]),
                        integer(&selection["height"]),
                    );
                    let first = region(roi, (place.0, place.1), screen).and_then(|area| {
                        search(detection, drawn, drawn_on, screen, Some(area), scaling)
                            .first()
                            .map(|found| found.0)
                    });
                    let wanted_sub = wanted["subs"]
                        .as_array()
                        .expect("the subs that were found")
                        .iter()
                        .find(|found| found["index_in_group"].as_u64() == Some(index as u64 + 1))
                        .map(place_of);
                    compared += 1;
                    if first != wanted_sub {
                        differences.push(format!(
                            "{name}, group {number}, sub {} of the main at {place:?}, on {screen_name}: found {first:?}, Alyvix 4 found {wanted_sub:?}",
                            index + 1
                        ));
                    }
                }
            }
        }
    }
    assert!(
        differences.is_empty(),
        "{} of {compared} searches and {read} readings differ from Alyvix 4:\n{}",
        differences.len(),
        differences.join("\n")
    );
    (compared, read)
}

#[test]
fn the_components_of_the_public_corpus_are_found_as_alyvix_4_finds_them() {
    let corpus = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../tools/golden/corpus");

    let (compared, read) = check(&corpus);

    // 68 definitions on 6 screenshots: 426 searches of a main and 34 of a sub.
    assert!(compared >= 460, "only {compared} searches were compared");
    // And the text subs that Alyvix 4 kept a reading of.
    assert!(read >= 47, "only {read} readings were compared");
}

/// The corpus of desktop screenshots that is not published. It runs where the variable
/// `ALYVIX_GOLDEN_LOCAL_CORPUS` names its folder.
#[test]
fn the_components_of_the_local_corpus_are_found_as_alyvix_4_finds_them() {
    let Some(corpus) = std::env::var_os("ALYVIX_GOLDEN_LOCAL_CORPUS") else {
        eprintln!("ALYVIX_GOLDEN_LOCAL_CORPUS is not set: the local corpus is not compared");
        return;
    };

    let (compared, _) = check(Path::new(&corpus));

    assert!(compared > 0, "the local corpus has no search to compare");
}

/// The arguments of `ContouringManager` of Alyvix 4, by their Python names.
fn contour_parameters(values: &Value) -> AxContourParameters {
    let real = |name: &str| {
        values[name]
            .as_f64()
            .unwrap_or_else(|| panic!("{name} is not a number"))
    };
    let whole = |name: &str| c_int::try_from(integer(&values[name])).expect("a small number");
    AxContourParameters {
        canny_threshold1: real("canny_threshold1"),
        canny_threshold2: real("canny_threshold2"),
        canny_aperture_size: whole("canny_apertureSize"),
        hough_threshold: whole("hough_threshold"),
        hough_min_line_length: real("hough_minLineLength"),
        hough_max_line_gap: real("hough_maxLineGap"),
        line_angle_tolerance: real("line_angle_tolerance"),
        ellipse_width: whole("ellipse_width"),
        ellipse_height: whole("ellipse_height"),
        text_roi_emptiness: real("text_roi_emptiness"),
        text_roi_proportion: real("text_roi_proportion"),
        image_roi_emptiness: real("image_roi_emptiness"),
        vline_hw_proportion: real("vline_hw_proportion"),
        vline_w_maxsize: whole("vline_w_maxsize"),
        hline_wh_proportion: real("hline_wh_proportion"),
        hline_h_maxsize: whole("hline_h_maxsize"),
        rect_w_minsize: whole("rect_w_minsize"),
        rect_h_minsize: whole("rect_h_minsize"),
        rect_w_maxsize_01: whole("rect_w_maxsize_01"),
        rect_h_maxsize_01: whole("rect_h_maxsize_01"),
        rect_w_maxsize_02: whole("rect_w_maxsize_02"),
        rect_h_maxsize_02: whole("rect_h_maxsize_02"),
        rect_hw_proportion: real("rect_hw_proportion"),
        rect_hw_w_maxsize: whole("rect_hw_w_maxsize"),
        rect_wh_proportion: real("rect_wh_proportion"),
        rect_wh_h_maxsize: whole("rect_wh_h_maxsize"),
        hrect_proximity: whole("hrect_proximity"),
        vrect_proximity: whole("vrect_proximity"),
        vrect_others_proximity: whole("vrect_others_proximity"),
        hrect_others_proximity: whole("hrect_others_proximity"),
    }
}

/// The boxes of pictures, of rectangles and of text that the kernel sees, each as
/// `[x, y, width, height]`.
fn contour(screen: &Screen, scaling: f64, parameters: &AxContourParameters) -> [Vec<[i64; 4]>; 3] {
    let kernel_screen = screen.as_kernel();
    let mut room = [16; 3];
    loop {
        let mut found = room.map(|capacity| vec![AxRectangle::default(); capacity]);
        let mut lists = found.each_mut().map(|boxes| AxRectangleList {
            boxes: boxes.as_mut_ptr(),
            capacity: boxes.len(),
            count: 0,
        });
        let [image, rect, text] = &mut lists;
        let mut error = no_error();
        // SAFETY: the screenshot points to buffers of the size it says, each list points to
        // room for `capacity` rectangles, and the parameters, the lists and `error` are valid
        // for the call.
        let status = unsafe {
            ax_auto_contour(
                &raw const kernel_screen,
                scaling,
                parameters,
                image,
                rect,
                text,
                &raw mut error,
            )
        };
        assert_eq!(status, AX_OK, "{}", message(&error));
        let counts = lists.map(|list| list.count);
        if counts
            .iter()
            .zip(&room)
            .all(|(count, capacity)| count <= capacity)
        {
            return std::array::from_fn(|kind| {
                found[kind][..counts[kind]]
                    .iter()
                    .map(|place| [place.x, place.y, place.width, place.height].map(i64::from))
                    .collect()
            });
        }
        room = counts;
    }
}

/// Compares the boxes of the contouring on every screenshot of a corpus with what Alyvix 4
/// saw, and gives the number of runs that were compared; `None` when the corpus has no
/// expected boxes.
fn check_contours(corpus: &Path) -> Option<usize> {
    let path = corpus.join("expected_contours.json");
    if !path.exists() {
        return None;
    }
    let expected = read_json(&path);
    let screens = read_screens(corpus);
    let sets = &expected["parameter_sets"];

    let mut compared = 0;
    let mut differences = Vec::new();
    for result in expected["results"].as_array().expect("the results") {
        let screen_name = result["screen"].as_str().expect("a screenshot name");
        let set_name = result["parameter_set"].as_str().expect("a parameter set");
        let set = &sets[set_name];
        let scaling = set["scaling_factor"].as_f64().expect("a scaling factor");
        let found = contour(
            &screens[screen_name],
            scaling,
            &contour_parameters(&set["parameters"]),
        );
        compared += 1;
        for (kind, found) in ["image_boxes", "rect_boxes", "text_boxes"]
            .iter()
            .zip(found)
        {
            let wanted: Vec<[i64; 4]> = result[kind]
                .as_array()
                .expect("a list of boxes")
                .iter()
                .map(|place| std::array::from_fn(|side| integer(&place[side])))
                .collect();
            if found != wanted {
                differences.push(format!(
                    "{kind} of {screen_name} with {set_name}: found {found:?}, Alyvix 4 saw {wanted:?}"
                ));
            }
        }
    }
    assert!(
        differences.is_empty(),
        "{} lists of boxes differ from Alyvix 4:\n{}",
        differences.len(),
        differences.join("\n")
    );
    Some(compared)
}

#[test]
fn the_contouring_of_the_public_corpus_gives_the_boxes_of_alyvix_4() {
    let corpus = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../tools/golden/corpus");

    let compared = check_contours(&corpus).expect("the public corpus has expected boxes");

    // 6 screenshots, each with 2 parameter sets.
    assert!(compared >= 12, "only {compared} contourings were compared");
}

/// The local corpus, where `ALYVIX_GOLDEN_LOCAL_CORPUS` names its folder and the folder has
/// expected boxes.
#[test]
fn the_contouring_of_the_local_corpus_gives_the_boxes_of_alyvix_4() {
    let Some(corpus) = std::env::var_os("ALYVIX_GOLDEN_LOCAL_CORPUS") else {
        eprintln!("ALYVIX_GOLDEN_LOCAL_CORPUS is not set: the local contouring is not compared");
        return;
    };

    match check_contours(Path::new(&corpus)) {
        Some(compared) => assert!(
            compared > 0,
            "the local corpus has no contouring to compare"
        ),
        None => eprintln!(
            "the local corpus has no expected_contours.json: its contouring is not compared"
        ),
    }
}
