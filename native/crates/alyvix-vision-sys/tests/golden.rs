// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The image, rectangle and contouring kernels against the golden corpus.
//!
//! The corpus (`tools/golden/corpus`) holds screenshots, definitions in the object format of
//! Alyvix 4, and what the Alyvix 4 engine found for every definition on every screenshot.
//! Here the main component of every group is searched with the kernels on the whole
//! screenshot, as Alyvix 4 does, and the places must be the same, in the same order. The sub
//! components need the regions of the safe crate and are checked there.
//!
//! The corpus also holds the boxes that the contouring of Alyvix 4 sees on every screenshot
//! with each parameter set (`expected_contours.json`): the contouring kernel must give the
//! same boxes, in the same order.

use std::collections::HashMap;
use std::ffi::c_int;
use std::fs::{self, File};
use std::io::BufReader;
use std::path::{Path, PathBuf};
use std::ptr;

use alyvix_vision_sys::{
    AX_MESSAGE_SIZE, AX_OK, AxContourParameters, AxError, AxMatch, AxRectangle, AxRectangleList,
    AxScreen, AxTemplate, ax_auto_contour, ax_find_rectangles, ax_match_template, ax_to_gray,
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

/// What the kernels find for the main component of one group: `(x, y, width, height, score)`.
/// A rectangle has no score.
fn search(
    main: &Value,
    drawn_on: &Screen,
    screen: &Screen,
    scaling: f64,
) -> Vec<(i64, i64, i64, i64, Option<f64>)> {
    let features = &main["detection"]["features"];
    let kernel_screen = screen.as_kernel();
    match main["detection"]["type"].as_str() {
        Some("image") => {
            let (roi, selection) = (&main["visuals"]["roi"], &main["visuals"]["selection"]);
            let x = usize::try_from(integer(&roi["screen_x"]) + integer(&selection["roi_dx"]));
            let y = usize::try_from(integer(&roi["screen_y"]) + integer(&selection["roi_dy"]));
            let width = usize::try_from(integer(&selection["width"])).expect("a width");
            let height = usize::try_from(integer(&selection["height"])).expect("a height");
            let pixels = drawn_on.crop(x.expect("a place"), y.expect("a place"), width, height);
            let wanted = AxTemplate {
                bgr: pixels.as_ptr(),
                width: to_c(width),
                height: to_c(height),
            };
            let likelihood = features["likelihood"].as_f64().expect("a likelihood");
            let colours = c_int::from(features["colors"].as_bool().expect("the colour choice"));
            let found: Vec<AxMatch> = collect(|matches, capacity, count| {
                // SAFETY: the screenshot and the template point to buffers of the sizes they
                // say, `matches` has room for `capacity` results, and `count` is valid for a
                // write. No error text is asked.
                unsafe {
                    ax_match_template(
                        &raw const kernel_screen,
                        ptr::null(),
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
                    (
                        i64::from(place.x),
                        i64::from(place.y),
                        i64::from(place.width),
                        i64::from(place.height),
                        Some(place.score),
                    )
                })
                .collect()
        }
        Some("rectangle") => {
            let limit = |side: &str, end: &str| {
                c_int::try_from(integer(&features[side][end])).expect("a limit of a size")
            };
            let found: Vec<AxRectangle> = collect(|rectangles, capacity, count| {
                // SAFETY: the screenshot points to buffers of the size it says, `rectangles`
                // has room for `capacity` results, and `count` is valid for a write. No error
                // text is asked.
                unsafe {
                    ax_find_rectangles(
                        &raw const kernel_screen,
                        ptr::null(),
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
                .map(|place| {
                    (
                        i64::from(place.x),
                        i64::from(place.y),
                        i64::from(place.width),
                        i64::from(place.height),
                        None,
                    )
                })
                .collect()
        }
        other => panic!("a main component cannot be {other:?}"),
    }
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

/// Compares every main component of a corpus with what Alyvix 4 found, and gives the number
/// of searches that were compared.
fn check(corpus: &Path) -> usize {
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
    let mut differences = Vec::new();
    for result in expected["results"].as_array().expect("the results") {
        let name = result["definition"].as_str().expect("a name");
        let screen_name = result["screen"].as_str().expect("a screenshot name");
        let definition = definitions[name];
        let drawn_on = &screens[definition["screen"].as_str().expect("a screenshot name")];
        let groups = definition["object"]["components"]["groups"]
            .as_array()
            .expect("the groups");
        for (number, group) in groups.iter().enumerate() {
            let main = &group["main"];
            if main.as_object().is_none_or(|fields| fields.is_empty()) {
                continue;
            }
            let found = search(main, drawn_on, &screens[screen_name], scaling);
            let wanted: Vec<&Value> = result["matches"]
                .as_array()
                .expect("the matches")
                .iter()
                .filter(|found| found["group"].as_u64() == Some(number as u64))
                .map(|found| &found["main"])
                .collect();
            compared += 1;
            let same = found.len() == wanted.len()
                && found.iter().zip(&wanted).all(|(found, wanted)| {
                    let score_is_near = match (found.4, wanted["score"].as_f64()) {
                        (Some(found), Some(wanted)) => (found - wanted).abs() <= SCORE_TOLERANCE,
                        // A rectangle, or a place where the tool could not read the score.
                        _ => true,
                    };
                    (found.0, found.1, found.2, found.3)
                        == (
                            integer(&wanted["x"]),
                            integer(&wanted["y"]),
                            integer(&wanted["width"]),
                            integer(&wanted["height"]),
                        )
                        && score_is_near
                });
            if !same {
                differences.push(format!(
                    "{name}, group {number}, on {screen_name}: found {found:?}, Alyvix 4 found {wanted:?}"
                ));
            }
        }
    }
    assert!(
        differences.is_empty(),
        "{} of {compared} searches differ from Alyvix 4:\n{}",
        differences.len(),
        differences.join("\n")
    );
    compared
}

#[test]
fn the_main_components_of_the_public_corpus_are_found_as_alyvix_4_finds_them() {
    let corpus = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../tools/golden/corpus");

    let compared = check(&corpus);

    // 67 definitions on 6 screenshots, two of them with more than one group.
    assert!(compared >= 402, "only {compared} searches were compared");
}

/// The corpus of desktop screenshots that is not published. It runs where the variable
/// `ALYVIX_GOLDEN_LOCAL_CORPUS` names its folder.
#[test]
fn the_main_components_of_the_local_corpus_are_found_as_alyvix_4_finds_them() {
    let Some(corpus) = std::env::var_os("ALYVIX_GOLDEN_LOCAL_CORPUS") else {
        eprintln!("ALYVIX_GOLDEN_LOCAL_CORPUS is not set: the local corpus is not compared");
        return;
    };

    let compared = check(Path::new(&corpus));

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
