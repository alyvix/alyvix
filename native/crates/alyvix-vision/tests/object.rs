// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The search of an object with more subs than Alyvix 4 allowed, on a picture made here.

use alyvix_vision::{
    Error, Group, ImageSearch, MainComponent, Rectangle, RectangleSearch, Region, Screenshot, Sub,
    SubComponent, TextReading, find_object,
};

const WIDTH: usize = 360;
const HEIGHT: usize = 240;
const MAIN: Rectangle = Rectangle {
    x: 8,
    y: 8,
    width: 16,
    height: 16,
};
const SUB_SIDE: i32 = 12;
/// Pixels of the region around each sub, on every side.
const MARGIN: i32 = 6;

/// The blue, green, red bytes of a picture of noise: every part of it is a template that
/// matches only where it was cut.
fn noise_bytes() -> Vec<u8> {
    let mut state: u32 = 12_345;
    (0..WIDTH * HEIGHT * 3)
        .map(|_| {
            state = state.wrapping_mul(1_103_515_245).wrapping_add(12_345);
            (state >> 16) as u8
        })
        .collect()
}

fn noise() -> Screenshot {
    Screenshot::new(noise_bytes(), WIDTH, HEIGHT).expect("a valid screenshot")
}

/// Thirty places on a grid of six columns and five rows, away from the main.
fn sub_places() -> Vec<Rectangle> {
    (0..30)
        .map(|place| Rectangle {
            x: 40 + (place % 6) * 50,
            y: 40 + (place / 6) * 40,
            width: SUB_SIDE,
            height: SUB_SIDE,
        })
        .collect()
}

fn image(screen: &Screenshot, place: Rectangle) -> ImageSearch {
    ImageSearch {
        template: screen.crop(place).expect("a box inside the picture"),
        likelihood: 0.9,
        match_colors: true,
    }
}

/// One group: the main and a sub for each place, each in a region a little larger than its
/// template.
fn object(screen: &Screenshot, places: &[Rectangle]) -> Vec<Group> {
    let subs = places
        .iter()
        .map(|&place| Sub {
            region: Region {
                dx: place.x - MARGIN - MAIN.x,
                dy: place.y - MARGIN - MAIN.y,
                width: SUB_SIDE + 2 * MARGIN,
                height: SUB_SIDE + 2 * MARGIN,
                ..Region::default()
            },
            component: SubComponent::Image(image(screen, place)),
        })
        .collect();
    vec![Group {
        main: MainComponent::Image(image(screen, MAIN)),
        subs,
    }]
}

fn no_text(_: &TextReading<'_>) -> Result<Option<Rectangle>, Error> {
    panic!("the object has no text sub")
}

#[test]
fn an_object_with_one_main_and_thirty_subs_is_found() {
    let screen = noise();
    let places = sub_places();

    let found = find_object(&screen, &object(&screen, &places), 1.0, no_text).expect("a search");

    assert_eq!(found.groups.len(), 1);
    assert_eq!(found.groups[0].len(), 1, "the main is found once");
    let main = &found.groups[0][0];
    assert_eq!(main.place, MAIN);
    let subs: Vec<Rectangle> = main.subs.iter().flatten().copied().collect();
    assert_eq!(subs, places);
    let appeared = found.appeared().expect("the object appeared");
    assert_eq!(appeared, [main]);
}

#[test]
fn an_object_does_not_appear_when_one_of_thirty_subs_is_not_in_its_region() {
    let screen = noise();
    let places = sub_places();
    let mut groups = object(&screen, &places);
    // The last sub is looked for one region further right, where it is not.
    groups[0].subs[29].region.dx += SUB_SIDE + 2 * MARGIN;

    let found = find_object(&screen, &groups, 1.0, no_text).expect("a search");

    let main = &found.groups[0][0];
    assert_eq!(main.subs[..29].iter().flatten().count(), 29);
    assert_eq!(main.subs[29], None);
    assert_eq!(found.appeared(), None);
    // The main and every sub that is there have the full score; the missing one a score
    // under its likelihood.
    let scores = &found.scores[0];
    assert_eq!(scores.len(), 31);
    assert!(
        scores[..30]
            .iter()
            .all(|score| score.is_some_and(|score| (score - 1.0).abs() < 0.0001)),
        "{scores:?}"
    );
    assert!(
        scores[30].is_some_and(|score| score < 0.9),
        "{:?}",
        scores[30]
    );
}

#[test]
fn a_sub_that_was_never_searched_has_no_score() {
    let screen = noise();
    let places = sub_places();
    let mut groups = object(&screen, &places[..2]);
    let rectangle = RectangleSearch {
        min_width: 5,
        max_width: 20,
        min_height: 5,
        max_height: 20,
    };
    groups[0].subs[1].component = SubComponent::Rectangle(rectangle);
    // A likelihood that no place reaches: the main is not found, so no sub is searched.
    if let MainComponent::Image(main) = &mut groups[0].main {
        main.likelihood = 1.5;
    }

    let found = find_object(&screen, &groups, 1.0, no_text).expect("a search");

    assert!(found.groups[0].is_empty());
    let scores = &found.scores[0];
    assert!(
        scores[0].is_some_and(|score| (score - 1.0).abs() < 0.0001),
        "{scores:?}"
    );
    assert_eq!(scores[1..], [None, None]);
}

#[test]
fn the_mains_of_every_group_are_kept_and_every_group_must_be_found() {
    let screen = noise();
    let places = sub_places();
    // Five groups: a main at each of the first five places, each with the place below it as
    // its only sub; the last sub is not there.
    let groups: Vec<Group> = (0..5)
        .map(|group| {
            let (main, below) = (places[group], places[group + 6]);
            let dx = if group == 4 { 100 } else { 0 };
            Group {
                main: MainComponent::Image(image(&screen, main)),
                subs: vec![Sub {
                    region: Region {
                        dx: below.x - MARGIN - main.x + dx,
                        dy: below.y - MARGIN - main.y,
                        width: SUB_SIDE + 2 * MARGIN,
                        height: SUB_SIDE + 2 * MARGIN,
                        ..Region::default()
                    },
                    component: SubComponent::Image(image(&screen, below)),
                }],
            }
        })
        .collect();

    let found = find_object(&screen, &groups, 1.0, no_text).expect("a search");

    let mains: Vec<Rectangle> = found
        .groups
        .iter()
        .flatten()
        .map(|main| main.place)
        .collect();
    assert_eq!(mains, places[..5]);
    let subs: Vec<Option<Rectangle>> = found
        .groups
        .iter()
        .flatten()
        .map(|main| main.subs[0])
        .collect();
    assert_eq!(
        subs,
        [
            Some(places[6]),
            Some(places[7]),
            Some(places[8]),
            Some(places[9]),
            None
        ]
    );
    assert_eq!(found.appeared(), None);

    let found = find_object(&screen, &groups[..4], 1.0, no_text).expect("a search");
    assert_eq!(found.appeared().map(|mains| mains.len()), Some(4));
}

#[test]
fn a_sub_keeps_the_first_of_the_places_found_in_its_region() {
    let mut bgr = noise_bytes();
    let pixel = |x: usize, y: usize| (y * WIDTH + x) * 3;
    // The patch at (100, 40) a second time at (140, 40), far enough not to be dropped as the
    // same place.
    for row in 40..52 {
        bgr.copy_within(pixel(100, row)..pixel(112, row), pixel(140, row));
    }
    // A flat area with two equal square outlines.
    for y in 150..230 {
        for x in 60..300 {
            let on_a_square = [100, 160].iter().any(|&left| {
                let inside = (left..left + 20).contains(&x) && (170..190).contains(&y);
                let border = !(left + 2..left + 18).contains(&x) || !(172..188).contains(&y);
                inside && border
            });
            let value = if on_a_square { 0 } else { 128 };
            bgr[pixel(x, y)..pixel(x, y) + 3].fill(value);
        }
    }
    let screen = Screenshot::new(bgr, WIDTH, HEIGHT).expect("a valid screenshot");
    let image_region = Region {
        dx: 94 - MAIN.x,
        dy: 34 - MAIN.y,
        width: 64,
        height: 24,
        ..Region::default()
    };
    let rectangle_region = Region {
        dx: 90 - MAIN.x,
        dy: 160 - MAIN.y,
        width: 100,
        height: 40,
        ..Region::default()
    };
    let squares = RectangleSearch {
        min_width: 15,
        max_width: 25,
        min_height: 15,
        max_height: 25,
    };
    let patch = Rectangle {
        x: 100,
        y: 40,
        width: SUB_SIDE,
        height: SUB_SIDE,
    };
    let groups = vec![Group {
        main: MainComponent::Image(image(&screen, MAIN)),
        subs: vec![
            Sub {
                region: image_region,
                component: SubComponent::Image(image(&screen, patch)),
            },
            Sub {
                region: rectangle_region,
                component: SubComponent::Rectangle(squares),
            },
        ],
    }];
    let area = |region: Region| Rectangle {
        x: MAIN.x + region.dx,
        y: MAIN.y + region.dy,
        width: region.width,
        height: region.height,
    };
    let patches = image(&screen, patch)
        .find(&screen, Some(area(image_region)), 1.0)
        .expect("a search")
        .matches;
    let outlines = squares
        .find(&screen, Some(area(rectangle_region)), 1.0)
        .expect("a search");
    assert!(
        patches.len() >= 2 && outlines.len() >= 2,
        "two places in each region"
    );

    let found = find_object(&screen, &groups, 1.0, no_text).expect("a search");

    assert_eq!(
        found.groups[0][0].subs,
        [Some(patches[0].place), Some(outlines[0])]
    );
    assert_eq!(patches[0].place, patch);
}
