// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! Which parts of a picture differ from the previous one. The comparison is exact: a tile is
//! changed when one byte of it differs.

use crate::layout::{Rect, TILE};

/// Above this share of changed tiles a picture is stored whole.
const MAX_CHANGED_PERCENT: usize = 45;

/// The rectangles of `current` that differ from `previous`, sorted by `y` and then by `x`.
/// `None` when so much changed that a key frame is smaller. Both pictures have the same size.
pub(crate) fn changed_rects(
    width: u32,
    height: u32,
    previous: &[u8],
    current: &[u8],
) -> Option<Vec<Rect>> {
    let columns = width.div_ceil(TILE);
    let rows = height.div_ceil(TILE);
    let row_bytes = width as usize * 3;
    let tile_changed = |row: u32, column: u32| {
        let left = (column * TILE) as usize * 3;
        let right = ((column + 1) * TILE).min(width) as usize * 3;
        (row * TILE..((row + 1) * TILE).min(height)).any(|y| {
            let line = y as usize * row_bytes;
            previous[line + left..line + right] != current[line + left..line + right]
        })
    };

    // In each row of tiles, neighbouring changed tiles make a run. A run goes on in the next
    // row when the run there starts and ends in the same columns.
    let mut changed_tiles = 0;
    let mut rects: Vec<Rect> = Vec::new();
    for row in 0..rows {
        let mut column = 0;
        while column < columns {
            if !tile_changed(row, column) {
                column += 1;
                continue;
            }
            let first = column;
            while column < columns && tile_changed(row, column) {
                column += 1;
            }
            changed_tiles += (column - first) as usize;
            let (x, y) = (first * TILE, row * TILE);
            let run_width = (column * TILE).min(width) - x;
            let run_height = ((row + 1) * TILE).min(height) - y;
            let above = rects
                .iter_mut()
                .find(|rect| rect.x == x && rect.width == run_width && rect.y + rect.height == y);
            match above {
                Some(rect) => rect.height += run_height,
                None => rects.push(Rect {
                    x,
                    y,
                    width: run_width,
                    height: run_height,
                }),
            }
        }
    }
    let all_tiles = (columns * rows) as usize;
    if changed_tiles * 100 > all_tiles * MAX_CHANGED_PERCENT {
        return None;
    }
    rects.sort_unstable_by_key(|rect| (rect.y, rect.x));
    Some(rects)
}

/// The pixels of one rectangle of a picture.
pub(crate) fn crop(width: u32, rgb: &[u8], rect: Rect) -> Vec<u8> {
    let mut out = Vec::with_capacity(rect.width as usize * rect.height as usize * 3);
    for y in rect.y..rect.y + rect.height {
        let start = (y as usize * width as usize + rect.x as usize) * 3;
        out.extend_from_slice(&rgb[start..start + rect.width as usize * 3]);
    }
    out
}

/// Write the pixels of a patch into a picture. The rectangle lies inside the picture.
pub(crate) fn paste(width: u32, rgb: &mut [u8], rect: Rect, patch: &[u8]) {
    let patch_row = rect.width as usize * 3;
    for (line, y) in patch.chunks_exact(patch_row).zip(rect.y..) {
        let start = (y as usize * width as usize + rect.x as usize) * 3;
        rgb[start..start + patch_row].copy_from_slice(line);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A black picture with the given pixels set to white.
    fn picture(width: u32, height: u32, white: &[(u32, u32)]) -> Vec<u8> {
        let mut rgb = vec![0; (width * height * 3) as usize];
        for &(x, y) in white {
            let at = ((y * width + x) * 3) as usize;
            rgb[at..at + 3].fill(255);
        }
        rgb
    }

    fn rect(x: u32, y: u32, width: u32, height: u32) -> Rect {
        Rect {
            x,
            y,
            width,
            height,
        }
    }

    #[test]
    fn changed_tiles_are_joined_along_rows_and_then_down() {
        // 5 x 4 tiles; the last column is 12 pixels wide and the last row 4 pixels high.
        let (width, height) = (140, 100);
        let before = picture(width, height, &[]);
        // Tiles (row, column): (0,1) (0,2), (1,1) (1,2), (2,2), (3,4) and (0,4).
        let after = picture(
            width,
            height,
            &[
                (40, 5),
                (70, 31),
                (63, 32),
                (64, 63),
                (95, 64),
                (139, 99),
                (130, 0),
            ],
        );
        let rects = changed_rects(width, height, &before, &after).unwrap();
        assert_eq!(
            rects,
            [
                rect(32, 0, 64, 64),
                rect(128, 0, 12, 32),
                rect(64, 64, 32, 32),
                rect(128, 96, 12, 4),
            ]
        );
        assert_eq!(
            changed_rects(width, height, &before, &before),
            Some(Vec::new())
        );
    }

    #[test]
    fn a_picture_that_changed_too_much_has_no_patches() {
        let (width, height) = (320, 32);
        let before = picture(width, height, &[]);
        let changed = |tiles: u32| {
            let white: Vec<_> = (0..tiles).map(|tile| (tile * 32, 0)).collect();
            changed_rects(width, height, &before, &picture(width, height, &white))
        };
        // 4 tiles of 10 are 40 %, 5 are 50 %: the limit is 45 %.
        assert!(changed(4).is_some());
        assert!(changed(5).is_none());
    }

    #[test]
    fn a_patch_is_cut_and_put_back() {
        let (width, height) = (70, 40);
        let source: Vec<u8> = (0..width * height * 3).map(|i| (i % 251) as u8).collect();
        let area = rect(64, 32, 6, 8);
        let patch = crop(width, &source, area);
        assert_eq!(patch.len(), 6 * 8 * 3);
        let mut target = picture(width, height, &[]);
        paste(width, &mut target, area, &patch);
        assert_eq!(crop(width, &target, area), patch);
        assert_eq!(
            crop(width, &target, rect(0, 0, 64, 32)),
            vec![0; 64 * 32 * 3]
        );
    }
}
