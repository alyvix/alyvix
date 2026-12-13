// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The vision against the golden corpus.
//!
//! The corpus (`tools/golden/corpus`) holds screenshots, definitions in the object format of
//! Alyvix 4, and what the Alyvix 4 engine found for every definition on every screenshot.
//!
//! - The main component of every group is searched on the whole screenshot, as Alyvix 4
//!   does: the places must be the same, in the same order, with the same scores.
//! - The whole object is searched with [`find_object`]: for every group the same mains, for
//!   each main the same subs that Alyvix 4 kept (by `index_in_group`), and the same
//!   decision "appeared".
//! - For every text sub the words that were read must be the text Alyvix 4 read, and the
//!   place Alyvix 4 kept must come from their rectangles.
//!
//! The corpus also holds the boxes that the contouring of Alyvix 4 sees on every screenshot
//! with each parameter set (`expected_contours.json`): the contouring must give the same
//! boxes, in the same order.

use std::cell::RefCell;
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::BufReader;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use alyvix_vision::{
    CONTOUR_PARAMETERS, Error, Group, ImageSearch, Language, MainComponent, Rectangle,
    RectangleSearch, Region, Screenshot, Sub, SubComponent, TextReading, Word, auto_contour,
    find_object,
};
use serde_json::Value;

/// Scores are equal within this distance: Alyvix 4 itself does not give the same last
/// digits on two machines.
const SCORE_TOLERANCE: f64 = 0.0001;

fn repository() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..")
}

/// A screenshot of a corpus, in the blue, green, red bytes that OpenCV reads.
fn read_screen(path: &Path) -> Screenshot {
    let file = File::open(path).unwrap_or_else(|problem| panic!("{}: {problem}", path.display()));
    let mut decoder = png::Decoder::new(BufReader::new(file));
    // Palettes and small bit depths become 8 bit samples, 16 bit samples lose their low byte:
    // what OpenCV does when it reads a colour picture.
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
    Screenshot::new(bgr, frame.width as usize, frame.height as usize).expect("a valid screenshot")
}

/// Every screenshot of a corpus, by file name.
fn read_screens(corpus: &Path) -> HashMap<String, Screenshot> {
    let mut screens = HashMap::new();
    for entry in fs::read_dir(corpus.join("screens")).expect("the folder of the screenshots") {
        let path = entry.expect("a file of the folder").path();
        let name = path
            .file_name()
            .and_then(|name| name.to_str())
            .expect("a file name")
            .to_owned();
        screens.insert(name, read_screen(&path));
    }
    screens
}

fn read_json(path: &Path) -> Value {
    let text =
        fs::read_to_string(path).unwrap_or_else(|problem| panic!("{}: {problem}", path.display()));
    serde_json::from_str(&text).unwrap_or_else(|problem| panic!("{}: {problem}", path.display()))
}

fn integer(value: &Value) -> i32 {
    value
        .as_i64()
        .and_then(|number| i32::try_from(number).ok())
        .unwrap_or_else(|| panic!("{value} is not a whole number"))
}

fn place_of(component: &Value) -> Rectangle {
    Rectangle {
        x: integer(&component["x"]),
        y: integer(&component["y"]),
        width: integer(&component["width"]),
        height: integer(&component["height"]),
    }
}

fn is_filled(component: &Value) -> bool {
    component
        .as_object()
        .is_some_and(|fields| !fields.is_empty())
}

/// The English language data of the package.
fn english() -> Language {
    let path = repository().join("alyvix/ocr/tessdata/eng.traineddata");
    let data = fs::read(&path).unwrap_or_else(|problem| panic!("{}: {problem}", path.display()));
    Language::new("eng", Arc::from(data)).expect("a language")
}

/// The image or rectangle component of a definition. `drawn` is the box of an image on the
/// screenshot it was drawn on.
enum Search {
    Image(ImageSearch),
    Rectangle(RectangleSearch),
}

fn search_of(detection: &Value, drawn: Rectangle, drawn_on: &Screenshot) -> Search {
    let features = &detection["features"];
    match detection["type"].as_str() {
        Some("image") => Search::Image(ImageSearch {
            template: drawn_on.crop(drawn).expect("a box inside the screenshot"),
            likelihood: features["likelihood"].as_f64().expect("a likelihood"),
            match_colors: features["colors"].as_bool().expect("the colour choice"),
        }),
        Some("rectangle") => Search::Rectangle(RectangleSearch {
            min_width: integer(&features["width"]["min"]),
            max_width: integer(&features["width"]["max"]),
            min_height: integer(&features["height"]["min"]),
            max_height: integer(&features["height"]["max"]),
        }),
        other => panic!("a component cannot be {other:?} here"),
    }
}

/// A group of a definition as the search takes it, with what the comparison needs to know of
/// it: the number of the group in Alyvix 4 (empty groups count too), and each sub with its
/// `index_in_group` (only the subs that are drawn count, from 1).
struct Definition<'a> {
    number: usize,
    subs: Vec<(u64, &'a Value)>,
}

fn object_of<'a>(
    definition: &'a Value,
    drawn_on: &Screenshot,
    language: &Language,
) -> (Vec<Group>, Vec<Definition<'a>>) {
    let mut groups = Vec::new();
    let mut described = Vec::new();
    let all = definition["object"]["components"]["groups"]
        .as_array()
        .expect("the groups");
    for (number, group) in all.iter().enumerate() {
        let main = &group["main"];
        if !is_filled(main) {
            continue;
        }
        let (roi, selection) = (&main["visuals"]["roi"], &main["visuals"]["selection"]);
        let drawn = Rectangle {
            x: integer(&roi["screen_x"]) + integer(&selection["roi_dx"]),
            y: integer(&roi["screen_y"]) + integer(&selection["roi_dy"]),
            width: integer(&selection["width"]),
            height: integer(&selection["height"]),
        };
        let main_component = match search_of(&main["detection"], drawn, drawn_on) {
            Search::Image(search) => MainComponent::Image(search),
            Search::Rectangle(search) => MainComponent::Rectangle(search),
        };
        let mut subs = Vec::new();
        let mut sub_values = Vec::new();
        for sub in group["subs"]
            .as_array()
            .expect("the subs")
            .iter()
            .filter(|sub| is_filled(sub))
        {
            let (roi, selection) = (&sub["visuals"]["roi"], &sub["visuals"]["selection"]);
            let region = Region {
                dx: integer(&roi["main_dx"]),
                dy: integer(&roi["main_dy"]),
                width: integer(&roi["width"]),
                height: integer(&roi["height"]),
                unlimited_left: roi["unlimited_left"].as_bool() == Some(true),
                unlimited_up: roi["unlimited_up"].as_bool() == Some(true),
                unlimited_right: roi["unlimited_right"].as_bool() == Some(true),
                unlimited_down: roi["unlimited_down"].as_bool() == Some(true),
            };
            let component = if sub["detection"]["type"] == "text" {
                SubComponent::Text(language.clone())
            } else {
                let sub_drawn = Rectangle {
                    x: drawn.x + region.dx + integer(&selection["roi_dx"]),
                    y: drawn.y + region.dy + integer(&selection["roi_dy"]),
                    width: integer(&selection["width"]),
                    height: integer(&selection["height"]),
                };
                match search_of(&sub["detection"], sub_drawn, drawn_on) {
                    Search::Image(search) => SubComponent::Image(search),
                    Search::Rectangle(search) => SubComponent::Rectangle(search),
                }
            };
            subs.push(Sub { region, component });
            sub_values.push((sub_values.len() as u64 + 1, sub));
        }
        groups.push(Group {
            main: main_component,
            subs,
        });
        described.push(Definition {
            number,
            subs: sub_values,
        });
    }
    (groups, described)
}

/// The text of `TextManager._find_sub`: every word after a space, with the long dash as a
/// minus, without the spaces at the ends.
fn text_of(words: &[Word]) -> String {
    let text = words
        .iter()
        .map(|word| word.text.replace('\u{2014}', "-"))
        .collect::<Vec<_>>()
        .join(" ");
    text.trim().to_owned()
}

/// The place of a reading without a pattern (and of a number): the rectangle around the
/// words, by the rule of `TextManager._find_sub` that leaves out a word reaching the corner
/// of the region. The words start at the corner of the area that was read, the region is
/// on the screenshot: Alyvix 4 compares the two as they are.
fn around(reading: &TextReading<'_>) -> Rectangle {
    let Some(area) = reading.area.filter(|_| !reading.words.is_empty()) else {
        return Rectangle::default();
    };
    let region = reading.region;
    let (mut x1, mut y1, mut x2, mut y2) = (999_999_999, 999_999_999, 0, 0);
    for word in reading.words {
        if word.right + 5 > region.width
            && word.bottom + 5 > region.height
            && word.left - 5 < region.x
            && word.top - 5 < region.y
        {
            continue;
        }
        x1 = x1.min(word.left);
        y1 = y1.min(word.top);
        x2 = x2.max(word.right);
        y2 = y2.max(word.bottom);
    }
    Rectangle {
        x: area.x + x1,
        y: area.y + y1,
        width: x2 - x1,
        height: y2 - y1,
    }
}

/// What the corpus run of one definition on one screenshot compared.
#[derive(Default)]
struct Counts {
    /// Mains on the whole screenshot, and image and rectangle subs in their region.
    searches: usize,
    /// Text subs that Alyvix 4 kept a reading of.
    readings: usize,
    /// Objects whose "appeared" was compared, without and with a text sub.
    objects: usize,
    objects_with_text: usize,
}

/// Compares a corpus with what Alyvix 4 found, and gives what was compared.
fn check(corpus: &Path) -> Counts {
    let language = english();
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

    let mut counts = Counts::default();
    let differences = RefCell::new(Vec::new());
    let differ = |difference: String| differences.borrow_mut().push(difference);
    for result in expected["results"].as_array().expect("the results") {
        let name = result["definition"].as_str().expect("a name");
        let screen_name = result["screen"].as_str().expect("a screenshot name");
        let screen = &screens[screen_name];
        let definition = definitions[name];
        let drawn_on = &screens[definition["screen"].as_str().expect("a screenshot name")];
        let (groups, described) = object_of(definition, drawn_on, &language);
        let matches = result["matches"].as_array().expect("the matches");
        let wanted_mains = |number: usize| -> Vec<&Value> {
            matches
                .iter()
                .filter(|found| found["group"].as_u64() == Some(number as u64))
                .collect()
        };

        // Every main on the whole screenshot, with its score.
        for (group, about) in groups.iter().zip(&described) {
            let found: Vec<(Rectangle, Option<f64>)> = match &group.main {
                MainComponent::Image(search) => search
                    .find(screen, None, scaling)
                    .expect("a search")
                    .matches
                    .into_iter()
                    .map(|found| (found.place, Some(found.score)))
                    .collect(),
                MainComponent::Rectangle(search) => search
                    .find(screen, None, scaling)
                    .expect("a search")
                    .into_iter()
                    .map(|place| (place, None))
                    .collect(),
            };
            let wanted = wanted_mains(about.number);
            counts.searches += 1;
            let same = found.len() == wanted.len()
                && found.iter().zip(&wanted).all(|((place, score), wanted)| {
                    let score_is_near = match (score, wanted["main"]["score"].as_f64()) {
                        (Some(found), Some(wanted)) => (found - wanted).abs() <= SCORE_TOLERANCE,
                        // A rectangle, or a place where the tool could not read the score.
                        _ => true,
                    };
                    *place == place_of(&wanted["main"]) && score_is_near
                });
            if !same {
                let mains: Vec<&Value> = wanted.iter().map(|found| &found["main"]).collect();
                differ(format!(
                    "{name}, group {}, on {screen_name}: found {found:?}, Alyvix 4 found {mains:?}",
                    about.number
                ));
            }
        }

        // The whole object. A text sub is decided by what can be checked here without the
        // Python patterns: a reading without a pattern is found at the rectangle around its
        // words, as in Alyvix 4. For a regular expression and a number, whether the sub is
        // found and, for an expression, which word it is, come from Python `re`: they
        // are taken from what Alyvix 4 kept, after the words and the place were checked.
        let mut readings = 0;
        let decide = |reading: &TextReading<'_>| -> Result<Option<Rectangle>, Error> {
            let about = &described[reading.group];
            let (index_in_group, sub) = about.subs[reading.sub];
            let roi = &sub["visuals"]["roi"];
            let main = (
                reading.region.x - integer(&roi["main_dx"]),
                reading.region.y - integer(&roi["main_dy"]),
            );
            let kept = wanted_mains(about.number)
                .into_iter()
                .find(|found| {
                    let place = place_of(&found["main"]);
                    (place.x, place.y) == main
                })
                .and_then(|found| {
                    found["subs"]
                        .as_array()
                        .expect("the subs that were found")
                        .iter()
                        .find(|kept| kept["index_in_group"].as_u64() == Some(index_in_group))
                });
            let features = &sub["detection"]["features"];
            let is_pattern = features["type"] == "detect" && features["detection"] == "regex";
            let is_plain = features["type"] == "map" && features["map"] == "None";
            let where_ = format!(
                "{name}, group {}, text sub {index_in_group} of the main at {main:?}, on {screen_name}",
                about.number
            );
            let Some(kept) = kept else {
                if is_plain {
                    differ(format!("{where_}: Alyvix 4 kept no reading"));
                }
                return Ok(None);
            };
            readings += 1;
            let text = text_of(reading.words);
            if kept["scraped_text"].as_str() != Some(text.as_str()) {
                differ(format!("{where_}: read {text:?}, Alyvix 4 kept {kept}"));
            }
            let place = place_of(kept);
            if is_pattern {
                let area = reading.area.unwrap_or_default();
                let is_a_word = reading.words.iter().any(|word| {
                    place
                        == Rectangle {
                            x: area.x + word.left,
                            y: area.y + word.top,
                            width: word.right - word.left,
                            height: word.bottom - word.top,
                        }
                });
                if place != Rectangle::default() && !is_a_word {
                    differ(format!(
                        "{where_}: the place of {kept} is not the rectangle of a word"
                    ));
                }
                return Ok(Some(place));
            }
            Ok(Some(around(reading)))
        };
        let object = find_object(screen, &groups, scaling, decide).expect("a search");
        counts.readings += readings;

        for (found, about) in object.groups.iter().zip(&described) {
            let wanted = wanted_mains(about.number);
            let mains: Vec<Rectangle> = found.iter().map(|main| main.place).collect();
            let wanted_places: Vec<Rectangle> = wanted
                .iter()
                .map(|found| place_of(&found["main"]))
                .collect();
            if mains != wanted_places {
                differ(format!(
                    "{name}, group {}, on {screen_name}: the object search found the mains {mains:?}, Alyvix 4 {wanted_places:?}",
                    about.number
                ));
                continue;
            }
            for (main, wanted) in found.iter().zip(&wanted) {
                let kept = wanted["subs"].as_array().expect("the subs that were found");
                for (place, (index_in_group, sub)) in main.subs.iter().zip(&about.subs) {
                    if sub["detection"]["type"] != "text" {
                        counts.searches += 1;
                    }
                    let wanted_place = kept
                        .iter()
                        .find(|kept| kept["index_in_group"].as_u64() == Some(*index_in_group))
                        .map(place_of);
                    if *place != wanted_place {
                        differ(format!(
                            "{name}, group {}, sub {index_in_group} of the main at {:?}, on {screen_name}: found {place:?}, Alyvix 4 kept {wanted_place:?}",
                            about.number, main.place
                        ));
                    }
                }
            }
        }

        let appeared = object.appeared().is_some();
        let has_text = described
            .iter()
            .flat_map(|about| &about.subs)
            .any(|(_, sub)| sub["detection"]["type"] == "text");
        if has_text {
            counts.objects_with_text += 1;
        } else {
            counts.objects += 1;
        }
        if result["appeared"].as_bool() != Some(appeared) {
            differ(format!(
                "{name} on {screen_name}: appeared is {appeared}, Alyvix 4 said {}",
                result["appeared"]
            ));
        }
    }
    let differences = differences.into_inner();
    assert!(
        differences.is_empty(),
        "{} differences from Alyvix 4 in {} searches, {} readings and {} objects:\n{}",
        differences.len(),
        counts.searches,
        counts.readings,
        counts.objects + counts.objects_with_text,
        differences.join("\n")
    );
    counts
}

#[test]
fn the_public_corpus_is_found_as_alyvix_4_finds_it() {
    let counts = check(&repository().join("tools/golden/corpus"));

    eprintln!(
        "public corpus: {} searches, {} readings, {} objects without and {} with a text sub",
        counts.searches, counts.readings, counts.objects, counts.objects_with_text
    );
    // 68 definitions on 6 screenshots: 426 searches of a main and 34 of a sub.
    assert!(
        counts.searches >= 460,
        "only {} searches were compared",
        counts.searches
    );
    // The text subs that Alyvix 4 kept a reading of.
    assert!(
        counts.readings >= 47,
        "only {} readings were compared",
        counts.readings
    );
    // Every definition on every screenshot: 47 definitions without a text sub, 21 with one.
    assert!(
        counts.objects >= 282,
        "only {} objects were compared",
        counts.objects
    );
    assert!(
        counts.objects_with_text >= 126,
        "only {} objects with a text sub were compared",
        counts.objects_with_text
    );
}

/// The corpus of desktop screenshots that is not published. It runs where the variable
/// `ALYVIX_GOLDEN_LOCAL_CORPUS` names its folder.
#[test]
fn the_local_corpus_is_found_as_alyvix_4_finds_it() {
    let Some(corpus) = std::env::var_os("ALYVIX_GOLDEN_LOCAL_CORPUS") else {
        eprintln!("ALYVIX_GOLDEN_LOCAL_CORPUS is not set: the local corpus is not compared");
        return;
    };

    let counts = check(Path::new(&corpus));

    eprintln!(
        "local corpus: {} searches, {} readings, {} objects without and {} with a text sub",
        counts.searches, counts.readings, counts.objects, counts.objects_with_text
    );
    assert!(
        counts.searches > 0,
        "the local corpus has no search to compare"
    );
}

/// What the object search gives for a definition with a text sub read without a pattern:
/// the places of the mains and subs, and the texts that were read.
fn read_object(
    screen: &Screenshot,
    groups: &[Group],
) -> (Vec<Vec<alyvix_vision::MainFound>>, Vec<String>) {
    let mut texts = Vec::new();
    let found = find_object(screen, groups, 1.0, |reading| -> Result<_, Error> {
        texts.push(text_of(reading.words));
        Ok(Some(around(reading)))
    })
    .expect("a search");
    (found.groups, texts)
}

#[test]
fn the_object_search_reads_text_on_several_threads_at_once() {
    let corpus = repository().join("tools/golden/corpus");
    let definitions = read_json(&corpus.join("definitions.json"));
    let definition = definitions["definitions"]
        .as_array()
        .expect("the definitions")
        .iter()
        .find(|definition| definition["id"] == "text_first_host")
        .expect("a definition with a text sub");
    let screen = read_screen(&corpus.join("screens/dashboard.png"));
    let (groups, _) = object_of(definition, &screen, &english());
    let alone = read_object(&screen, &groups);
    assert!(
        alone.1.iter().any(|text| !text.is_empty()),
        "some text is read"
    );

    // Each thread opens its own engine at its first reading and keeps it for the second.
    let results: Vec<_> = std::thread::scope(|scope| {
        let threads: Vec<_> = (0..4)
            .map(|_| scope.spawn(|| [read_object(&screen, &groups), read_object(&screen, &groups)]))
            .collect();
        threads
            .into_iter()
            .map(|thread| thread.join().expect("a thread that ends"))
            .collect()
    });

    for result in results.iter().flatten() {
        assert_eq!(*result, alone);
    }
}

/// Checks that a parameter set of the corpus is the one of [`CONTOUR_PARAMETERS`], by the
/// Python names of `ContouringManager`.
fn check_parameters(name: &str, values: &Value) {
    let p = CONTOUR_PARAMETERS;
    let ours = [
        ("canny_threshold1", p.canny_threshold1),
        ("canny_threshold2", p.canny_threshold2),
        ("canny_apertureSize", p.canny_aperture_size.into()),
        ("hough_threshold", p.hough_threshold.into()),
        ("hough_minLineLength", p.hough_min_line_length),
        ("hough_maxLineGap", p.hough_max_line_gap),
        ("line_angle_tolerance", p.line_angle_tolerance),
        ("ellipse_width", p.ellipse_width.into()),
        ("ellipse_height", p.ellipse_height.into()),
        ("text_roi_emptiness", p.text_roi_emptiness),
        ("text_roi_proportion", p.text_roi_proportion),
        ("image_roi_emptiness", p.image_roi_emptiness),
        ("vline_hw_proportion", p.vline_hw_proportion),
        ("vline_w_maxsize", p.vline_w_maxsize.into()),
        ("hline_wh_proportion", p.hline_wh_proportion),
        ("hline_h_maxsize", p.hline_h_maxsize.into()),
        ("rect_w_minsize", p.rect_w_minsize.into()),
        ("rect_h_minsize", p.rect_h_minsize.into()),
        ("rect_w_maxsize_01", p.rect_w_maxsize_01.into()),
        ("rect_h_maxsize_01", p.rect_h_maxsize_01.into()),
        ("rect_w_maxsize_02", p.rect_w_maxsize_02.into()),
        ("rect_h_maxsize_02", p.rect_h_maxsize_02.into()),
        ("rect_hw_proportion", p.rect_hw_proportion),
        ("rect_hw_w_maxsize", p.rect_hw_w_maxsize.into()),
        ("rect_wh_proportion", p.rect_wh_proportion),
        ("rect_wh_h_maxsize", p.rect_wh_h_maxsize.into()),
        ("hrect_proximity", p.hrect_proximity.into()),
        ("vrect_proximity", p.vrect_proximity.into()),
        ("vrect_others_proximity", p.vrect_others_proximity.into()),
        ("hrect_others_proximity", p.hrect_others_proximity.into()),
    ];
    let given = values.as_object().expect("the parameters");
    assert_eq!(given.len(), ours.len(), "the parameters of {name}");
    for (parameter, value) in ours {
        assert_eq!(
            given[parameter].as_f64(),
            Some(value),
            "{parameter} of {name}"
        );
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
    for (name, set) in sets.as_object().expect("the parameter sets") {
        check_parameters(name, &set["parameters"]);
    }

    let mut compared = 0;
    let mut differences = Vec::new();
    for result in expected["results"].as_array().expect("the results") {
        let screen_name = result["screen"].as_str().expect("a screenshot name");
        let set_name = result["parameter_set"].as_str().expect("a parameter set");
        let scaling = sets[set_name]["scaling_factor"]
            .as_f64()
            .expect("a scaling factor");
        let found = auto_contour(&screens[screen_name], scaling).expect("a contouring");
        compared += 1;
        for (kind, found) in [
            ("image_boxes", found.images),
            ("rect_boxes", found.rectangles),
            ("text_boxes", found.texts),
        ] {
            let wanted: Vec<Rectangle> = result[kind]
                .as_array()
                .expect("a list of boxes")
                .iter()
                .map(|place| Rectangle {
                    x: integer(&place[0]),
                    y: integer(&place[1]),
                    width: integer(&place[2]),
                    height: integer(&place[3]),
                })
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
    let compared = check_contours(&repository().join("tools/golden/corpus"))
        .expect("the public corpus has expected boxes");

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
