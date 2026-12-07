// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The image and rectangle kernels against the golden corpus.
//!
//! The corpus (`tools/golden/corpus`) holds screenshots, definitions in the object format of
//! Alyvix 4, and what the Alyvix 4 engine found for every definition on every screenshot.
//! Here the main component of every group is searched with the kernels on the whole
//! screenshot, as Alyvix 4 does, and the places must be the same, in the same order. The sub
//! components need the regions of the safe crate and are checked there.

use std::collections::HashMap;
use std::ffi::c_int;
use std::fs::{self, File};
use std::io::BufReader;
use std::path::{Path, PathBuf};
use std::ptr;

use alyvix_vision_sys::{
    AX_MESSAGE_SIZE, AX_OK, AxError, AxMatch, AxRectangle, AxScreen, AxTemplate,
    ax_find_rectangles, ax_match_template, ax_to_gray,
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

/// Compares every main component of a corpus with what Alyvix 4 found, and gives the number
/// of searches that were compared.
fn check(corpus: &Path) -> usize {
    let read = |name: &str| -> Value {
        let path = corpus.join(name);
        let text = fs::read_to_string(&path)
            .unwrap_or_else(|problem| panic!("{}: {problem}", path.display()));
        serde_json::from_str(&text)
            .unwrap_or_else(|problem| panic!("{}: {problem}", path.display()))
    };
    let definitions = read("definitions.json");
    let expected = read("expected.json");
    // "1280*800@100": the scaling is the percentage after the at sign.
    let resolution = definitions["resolution"].as_str().expect("a resolution");
    let percent: f64 = resolution
        .split('@')
        .nth(1)
        .and_then(|text| text.parse().ok())
        .expect("a scaling");
    let scaling = percent / 100.0;

    let mut screens: HashMap<String, Screen> = HashMap::new();
    for entry in fs::read_dir(corpus.join("screens")).expect("the folder of the screenshots") {
        let path = entry.expect("a file of the folder").path();
        let name = path
            .file_name()
            .and_then(|name| name.to_str())
            .expect("a file name")
            .to_owned();
        screens.insert(name, Screen::read(&path));
    }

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
