// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The search of an object: groups of a main component and its sub components.
//!
//! Port of `EngineManager.worker` (Alyvix 3, `alyvix/core/engine/__init__.py`) for one
//! screenshot, with any number of groups and of subs. For every group, every place of its
//! main is taken; around each place every sub is searched in its region and its first result
//! is kept. A group is found when one of its mains has all its subs, and the object has
//! appeared when every group is found.

use crate::ocr::read_on_this_thread;
use crate::{Error, ImageSearch, Language, Rectangle, RectangleSearch, Screenshot, Word};

/// The part of the screenshot where a sub is searched, as it was drawn: `dx` and `dy` from the
/// place of the main, `width` x `height` pixels, and the sides that have no limit (they go to
/// the border of the screenshot).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Region {
    pub dx: i32,
    pub dy: i32,
    pub width: i32,
    pub height: i32,
    pub unlimited_left: bool,
    pub unlimited_up: bool,
    pub unlimited_right: bool,
    pub unlimited_down: bool,
}

impl Region {
    /// The region drawn for the sub, moved with the main that was found at `main`.
    fn moved(&self, main: Rectangle) -> Rectangle {
        Rectangle {
            x: main.x.saturating_add(self.dx),
            y: main.y.saturating_add(self.dy),
            width: self.width,
            height: self.height,
        }
    }

    /// The `Roi` handling at the top of `ImageManager.find`, `RectangleManager.find` and
    /// `TextManager._find_sub` (Alyvix 3): the moved region, without limit on the sides that
    /// say so, cut to the screenshot. None when no pixel is left.
    fn cut(&self, moved: Rectangle, screen: &Screenshot) -> Option<Rectangle> {
        let (width, height) = (i64::from(screen.width), i64::from(screen.height));
        let (left, top) = (i64::from(moved.x), i64::from(moved.y));
        let right = left + i64::from(moved.width);
        let bottom = top + i64::from(moved.height);
        let x1 = if self.unlimited_left { 0 } else { left }.clamp(0, width);
        let x2 = if self.unlimited_right { width } else { right }.clamp(0, width);
        let y1 = if self.unlimited_up { 0 } else { top }.clamp(0, height);
        let y2 = if self.unlimited_down { height } else { bottom }.clamp(0, height);
        if x2 <= x1 || y2 <= y1 {
            return None;
        }
        // Every value is inside the screenshot, whose sides are `i32`.
        let side = |number: i64| i32::try_from(number).unwrap_or_default();
        Some(Rectangle {
            x: side(x1),
            y: side(y1),
            width: side(x2 - x1),
            height: side(y2 - y1),
        })
    }
}

/// What a main component looks for. A text is never a main, as in Alyvix 3.
pub enum MainComponent {
    Image(ImageSearch),
    Rectangle(RectangleSearch),
}

/// What a sub component looks for. A text is read with the language given; what the words
/// mean is decided by the caller of [`find_object`].
pub enum SubComponent {
    Image(ImageSearch),
    Rectangle(RectangleSearch),
    Text(Language),
}

/// A sub component and the region around its main where it is searched.
pub struct Sub {
    pub region: Region,
    pub component: SubComponent,
}

/// A main component with its subs.
pub struct Group {
    pub main: MainComponent,
    pub subs: Vec<Sub>,
}

/// One reading of a text sub, for the caller of [`find_object`] to decide.
#[derive(Debug)]
pub struct TextReading<'a> {
    /// The place of the group in the list given to [`find_object`].
    pub group: usize,
    /// The place of the sub in the subs of its group.
    pub sub: usize,
    /// The region drawn for the sub, moved with its main, before the sides without limit
    /// and the cut to the screenshot: `roi` in `TextManager._find_sub`.
    pub region: Rectangle,
    /// The part of the screenshot that was read, None when nothing of the region is inside
    /// the screenshot. The rectangles of the words start at its corner.
    pub area: Option<Rectangle>,
    /// The words that were read, in the order Tesseract gives them.
    pub words: &'a [Word],
}

/// A place of a main and, for each of its subs in order, the first place found in its
/// region, or None.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MainFound {
    pub place: Rectangle,
    pub subs: Vec<Option<Rectangle>>,
}

impl MainFound {
    fn is_complete(&self) -> bool {
        self.subs.iter().all(Option::is_some)
    }
}

/// What [`find_object`] found: for each group, every place of its main with its subs, in
/// the order of the search (`_components_found` of Alyvix 3); and for each group the best
/// score of each component, the main first and then its subs: the highest of all the
/// searches of that image component (a sub is searched around every place of the main), None
/// for a rectangle, a text, and an image that was never searched or had no score.
#[derive(Debug, Clone, PartialEq)]
pub struct ObjectFound {
    pub groups: Vec<Vec<MainFound>>,
    pub scores: Vec<Vec<Option<f64>>>,
}

impl ObjectFound {
    /// When every group is found, the first main of each group that has all its subs, the one
    /// Alyvix 3 acts on; otherwise None. An object without groups never appears.
    pub fn appeared(&self) -> Option<Vec<&MainFound>> {
        if self.groups.is_empty() {
            return None;
        }
        self.groups
            .iter()
            .map(|mains| mains.iter().find(|main| main.is_complete()))
            .collect()
    }
}

/// Looks for an object in a screenshot. `scaling_factor` is the scaling of the screen (1 for
/// 100 %).
///
/// A text sub is read with the engine of this thread for its language (opened by the first
/// reading of the thread), and `read_text` gets the words: it answers with the place of the
/// sub, or None when the sub is not found. Alyvix 3 decides this with Python patterns, and
/// counts a plain reading as found even without words, at the place `(0, 0, 0, 0)`. An error
/// of `read_text` stops the search and is given back as it is.
pub fn find_object<E: From<Error>>(
    screen: &Screenshot,
    groups: &[Group],
    scaling_factor: f64,
    mut read_text: impl FnMut(&TextReading<'_>) -> Result<Option<Rectangle>, E>,
) -> Result<ObjectFound, E> {
    let mut found = Vec::with_capacity(groups.len());
    let mut scores = Vec::with_capacity(groups.len());
    for (group_index, group) in groups.iter().enumerate() {
        let mut group_scores = vec![None; group.subs.len() + 1];
        let mains: Vec<Rectangle> = match &group.main {
            MainComponent::Image(search) => {
                let searched = search.find(screen, None, scaling_factor)?;
                group_scores[0] = searched.best;
                searched
                    .matches
                    .into_iter()
                    .map(|found| found.place)
                    .collect()
            }
            MainComponent::Rectangle(search) => search.find(screen, None, scaling_factor)?,
        };
        let mut group_found = Vec::with_capacity(mains.len());
        for main in mains {
            let mut subs = Vec::with_capacity(group.subs.len());
            for (sub_index, sub) in group.subs.iter().enumerate() {
                let region = sub.region.moved(main);
                let area = sub.region.cut(region, screen);
                let first = match (&sub.component, area) {
                    (SubComponent::Image(search), Some(area)) => {
                        let searched = search.find(screen, Some(area), scaling_factor)?;
                        let score = &mut group_scores[sub_index + 1];
                        *score = higher(*score, searched.best);
                        searched.matches.first().map(|found| found.place)
                    }
                    (SubComponent::Rectangle(search), Some(area)) => search
                        .find(screen, Some(area), scaling_factor)?
                        .first()
                        .copied(),
                    (SubComponent::Image(_) | SubComponent::Rectangle(_), None) => None,
                    (SubComponent::Text(language), area) => {
                        let words = match area {
                            Some(area) => read_on_this_thread(language, screen, area)?,
                            None => Vec::new(),
                        };
                        read_text(&TextReading {
                            group: group_index,
                            sub: sub_index,
                            region,
                            area,
                            words: &words,
                        })?
                    }
                };
                subs.push(first);
            }
            group_found.push(MainFound { place: main, subs });
        }
        found.push(group_found);
        scores.push(group_scores);
    }
    Ok(ObjectFound {
        groups: found,
        scores,
    })
}

fn higher(one: Option<f64>, other: Option<f64>) -> Option<f64> {
    match (one, other) {
        (Some(one), Some(other)) => Some(one.max(other)),
        _ => one.or(other),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SCREEN: (usize, usize) = (100, 80);

    fn screen() -> Screenshot {
        Screenshot::new(vec![0; SCREEN.0 * SCREEN.1 * 3], SCREEN.0, SCREEN.1)
            .expect("a valid screenshot")
    }

    fn rectangle(x: i32, y: i32, width: i32, height: i32) -> Rectangle {
        Rectangle {
            x,
            y,
            width,
            height,
        }
    }

    fn region(dx: i32, dy: i32, width: i32, height: i32) -> Region {
        Region {
            dx,
            dy,
            width,
            height,
            ..Region::default()
        }
    }

    fn area(region: &Region, main: (i32, i32)) -> Option<Rectangle> {
        let moved = region.moved(rectangle(main.0, main.1, 5, 5));
        region.cut(moved, &screen())
    }

    #[test]
    fn a_region_moves_with_its_main() {
        assert_eq!(
            area(&region(-4, 6, 20, 10), (30, 20)),
            Some(rectangle(26, 26, 20, 10))
        );
    }

    #[test]
    fn a_region_is_cut_to_the_screenshot() {
        assert_eq!(
            area(&region(-10, -10, 30, 30), (5, 5)),
            Some(rectangle(0, 0, 25, 25))
        );
        assert_eq!(
            area(&region(0, 0, 30, 30), (90, 70)),
            Some(rectangle(90, 70, 10, 10))
        );
    }

    #[test]
    fn a_region_outside_the_screenshot_or_without_pixels_has_no_area() {
        assert_eq!(area(&region(200, 0, 10, 10), (0, 0)), None);
        assert_eq!(area(&region(-30, 0, 10, 10), (0, 0)), None);
        assert_eq!(area(&region(0, 0, 0, 10), (10, 10)), None);
        assert_eq!(area(&region(0, 0, 10, -5), (10, 10)), None);
    }

    #[test]
    fn each_side_without_limit_goes_to_the_border() {
        let drawn = region(10, 10, 20, 15);
        let main = (20, 20);
        let unlimited = |change: fn(&mut Region)| {
            let mut region = drawn;
            change(&mut region);
            area(&region, main)
        };

        assert_eq!(
            unlimited(|region| region.unlimited_left = true),
            Some(rectangle(0, 30, 50, 15))
        );
        assert_eq!(
            unlimited(|region| region.unlimited_up = true),
            Some(rectangle(30, 0, 20, 45))
        );
        assert_eq!(
            unlimited(|region| region.unlimited_right = true),
            Some(rectangle(30, 30, 70, 15))
        );
        assert_eq!(
            unlimited(|region| region.unlimited_down = true),
            Some(rectangle(30, 30, 20, 50))
        );
    }

    #[test]
    fn a_side_without_limit_also_reaches_a_region_that_starts_outside() {
        let mut beyond = region(200, 0, 10, 10);
        beyond.unlimited_left = true;

        assert_eq!(area(&beyond, (0, 0)), Some(rectangle(0, 0, 100, 10)));
    }

    fn main_found(subs: &[bool]) -> MainFound {
        MainFound {
            place: Rectangle::default(),
            subs: subs
                .iter()
                .map(|&found| found.then(Rectangle::default))
                .collect(),
        }
    }

    fn object(groups: Vec<Vec<MainFound>>) -> ObjectFound {
        ObjectFound {
            groups,
            scores: Vec::new(),
        }
    }

    #[test]
    fn an_object_appears_when_every_group_has_a_main_with_all_its_subs() {
        let object = object(vec![
            vec![main_found(&[true, false]), main_found(&[true, true])],
            vec![main_found(&[])],
        ]);

        let appeared = object.appeared().expect("every group is found");

        assert!(std::ptr::eq(appeared[0], &object.groups[0][1]));
        assert!(std::ptr::eq(appeared[1], &object.groups[1][0]));
    }

    #[test]
    fn an_object_does_not_appear_when_one_group_is_missing() {
        let incomplete = object(vec![vec![main_found(&[true])], vec![main_found(&[false])]]);
        let no_main = object(vec![vec![main_found(&[true])], vec![]]);
        let no_group = object(vec![]);

        assert_eq!(incomplete.appeared(), None);
        assert_eq!(no_main.appeared(), None);
        assert_eq!(no_group.appeared(), None);
    }
}
