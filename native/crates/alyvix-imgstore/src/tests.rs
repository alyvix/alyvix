// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

use proptest::prelude::*;

use crate::{Codec, Error, Frame, Picture, Store, StoreWriter, rebuild_chain};

const FIXTURES: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../alyvix/spec/fixtures/imgstore"
);

fn fixture(name: &str) -> Vec<u8> {
    std::fs::read(format!("{FIXTURES}/{name}")).unwrap()
}

/// A small generator of numbers, so that a test builds the same pictures everywhere.
struct Random(u64);

impl Random {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    fn below(&mut self, limit: u32) -> u32 {
        (self.next() % u64::from(limit)) as u32
    }
}

fn noise(width: u32, height: u32, random: &mut Random) -> Picture {
    let pixels = (0..width * height * 3)
        .map(|_| random.next() as u8)
        .collect();
    Picture::new(width, height, pixels).unwrap()
}

/// The same picture with one rectangle filled with a new colour.
fn with_rectangle(picture: &Picture, random: &mut Random) -> Picture {
    let (width, height) = (picture.width(), picture.height());
    let (x, y) = (random.below(width), random.below(height));
    let (w, h) = (1 + random.below(width - x), 1 + random.below(height - y));
    let colour = [
        random.next() as u8,
        random.next() as u8,
        random.next() as u8,
    ];
    let mut pixels = picture.pixels().to_vec();
    for row in y..y + h {
        let start = ((row * width + x) * 3) as usize;
        for pixel in pixels[start..start + (w * 3) as usize].chunks_exact_mut(3) {
            pixel.copy_from_slice(&colour);
        }
    }
    Picture::new(width, height, pixels).unwrap()
}

/// A sequence of pictures as a session gives them: most differ a little from the one before,
/// some are equal to it, some are new, some have another size.
fn session(seed: u64, steps: &[u8]) -> Vec<Picture> {
    let mut random = Random(seed | 1);
    let size = |random: &mut Random| (1 + random.below(100), 1 + random.below(80));
    let (width, height) = size(&mut random);
    let mut pictures = vec![noise(width, height, &mut random)];
    for step in steps {
        let last = &pictures[pictures.len() - 1];
        let next = match step % 8 {
            0 => last.clone(),
            1 => noise(last.width(), last.height(), &mut random),
            2 => {
                let (width, height) = size(&mut random);
                noise(width, height, &mut random)
            }
            _ => with_rectangle(last, &mut random),
        };
        pictures.push(next);
    }
    pictures
}

fn store_of(pictures: &[Picture], codec: Codec) -> Vec<u8> {
    let mut writer = StoreWriter::new(codec).unwrap();
    for picture in pictures {
        writer.push(picture).unwrap();
    }
    assert_eq!(writer.len(), pictures.len());
    writer.finish().unwrap()
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(48))]

    #[test]
    fn every_sequence_is_rebuilt_bit_for_bit(
        seed in any::<u64>(),
        steps in prop::collection::vec(any::<u8>(), 0..40),
        png in any::<bool>(),
    ) {
        let pictures = session(seed, &steps);
        let bytes = store_of(&pictures, if png { Codec::Png } else { Codec::WebpLossless });
        let store = Store::open(&bytes).unwrap();
        prop_assert_eq!(store.frames().len(), pictures.len());
        let rebuilt: Vec<Picture> = store.pictures().collect::<Result<_, _>>().unwrap();
        prop_assert!(rebuilt == pictures);
        // One frame alone, through its chain, gives the same picture.
        let index = seed as usize % pictures.len();
        prop_assert!(store.rebuild(index).unwrap() == pictures[index]);
        prop_assert!(store.frames().iter().all(|frame| frame.chain <= 16));
    }
}

#[test]
fn the_fixtures_of_the_specification_are_read() {
    let empty = fixture("empty.axs");
    assert!(Store::open(&empty).unwrap().frames().is_empty());
    assert_eq!(
        StoreWriter::new(Codec::Png).unwrap().finish().unwrap(),
        empty
    );

    let bytes = fixture("two_frames.axs");
    let store = Store::open(&bytes).unwrap();
    let tile = |colour: [u8; 3]| colour.repeat(32);
    let rows = |left: [u8; 3], right: [u8; 3]| [tile(left), tile(right)].concat().repeat(32);
    let (red, green, blue) = ([255, 0, 0], [0, 255, 0], [0, 0, 255]);
    assert_eq!(store.frames().len(), 2);
    assert_eq!(store.frames()[1].base, Some(0));
    assert_eq!(store.rebuild(0).unwrap().pixels(), rows(red, blue));
    assert_eq!(store.rebuild(1).unwrap().pixels(), rows(red, green));
    assert!(matches!(store.rebuild(2), Err(Error::NoSuchFrame(2))));
}

/// `session.axs` holds 50 screenshots of a browser session of 1280 x 800 pixels (see
/// `alyvix/spec/imgstore.md`). They are packed again here, so the test measures the writer of today.
#[test]
fn a_session_of_50_screenshots_is_five_times_smaller_than_png_files() {
    let fixture = fixture("session.axs");
    let pictures: Vec<Picture> = Store::open(&fixture)
        .unwrap()
        .pictures()
        .collect::<Result<_, _>>()
        .unwrap();
    assert_eq!(pictures.len(), 50);
    let png_files: usize = pictures
        .iter()
        .map(|picture| {
            crate::codec::encode(
                Codec::Png,
                picture.width(),
                picture.height(),
                picture.pixels(),
                0,
            )
            .unwrap()
            .len()
        })
        .sum();
    let store = store_of(&pictures, Codec::WebpLossless);
    assert!(
        store.len() * 5 <= png_files,
        "{} bytes as a store, {png_files} bytes as PNG files",
        store.len()
    );
    assert!(
        Store::open(&store)
            .unwrap()
            .pictures()
            .map(Result::unwrap)
            .eq(pictures)
    );
}

#[test]
fn a_picture_becomes_a_delta_frame_only_when_that_is_allowed() {
    let mut random = Random(7);
    let first = noise(96, 64, &mut random);
    let mut pictures = vec![first.clone()];
    // 20 small changes: the chain must be cut after 16 delta frames.
    for _ in 0..20 {
        let mut pixels = pictures[pictures.len() - 1].pixels().to_vec();
        pixels[0] = pixels[0].wrapping_add(1);
        pictures.push(Picture::new(96, 64, pixels).unwrap());
    }
    // Another size, then a picture where everything changed.
    pictures.push(noise(64, 64, &mut random));
    pictures.push(noise(64, 64, &mut random));

    let bytes = store_of(&pictures, Codec::WebpLossless);
    let store = Store::open(&bytes).unwrap();
    let keys: Vec<usize> = (0..pictures.len())
        .filter(|index| store.frames()[*index].base.is_none())
        .collect();
    assert_eq!(keys, [0, 17, 21, 22]);
    assert_eq!(store.frames()[16].chain, 16);
    // A delta frame of one tile is much smaller than its key frame.
    assert!(store.payload(1).unwrap().len() * 4 < store.payload(0).unwrap().len());
    assert!(store.pictures().map(Result::unwrap).eq(pictures));
}

#[test]
fn a_lossy_picture_is_a_key_frame_and_so_is_the_next_one() {
    let mut random = Random(3);
    let picture = with_rectangle(&noise(64, 48, &mut random), &mut random);
    let mut writer = StoreWriter::new(Codec::WebpLossless).unwrap();
    assert!(matches!(
        StoreWriter::new(Codec::WebpLossy),
        Err(Error::InvalidPicture(_))
    ));
    assert!(matches!(
        writer.push_lossy(&picture, 101),
        Err(Error::InvalidPicture(_))
    ));
    writer.push_lossy(&picture, 80).unwrap();
    writer.push(&picture).unwrap();
    let bytes = writer.finish().unwrap();
    let store = Store::open(&bytes).unwrap();
    assert_eq!(store.frames()[0].codec, Codec::WebpLossy);
    assert_eq!(store.frames()[0].pixels_sha256, [0; 32]);
    assert_eq!(store.frames()[1].base, None);
    let lossy = store.rebuild(0).unwrap();
    assert_eq!((lossy.width(), lossy.height()), (64, 48));
    assert!(store.rebuild(1).unwrap() == picture);
}

#[test]
fn pictures_with_impossible_sizes_are_refused() {
    for (width, height, bytes) in [(0, 1, 0), (1, 0, 0), (65_536, 1, 65_536 * 3), (2, 2, 11)] {
        let result = Picture::new(width, height, vec![0; bytes]);
        assert!(
            matches!(result, Err(Error::InvalidPicture(_))),
            "{width} x {height}"
        );
    }
}

/// A PNG file of 2 x 1 pixels. `palette` is for an indexed file.
fn png_file(
    color: png::ColorType,
    depth: png::BitDepth,
    samples: &[u8],
    palette: Option<&[u8]>,
) -> Vec<u8> {
    let mut file = Vec::new();
    let mut encoder = png::Encoder::new(&mut file, 2, 1);
    encoder.set_color(color);
    encoder.set_depth(depth);
    if let Some(palette) = palette {
        encoder.set_palette(palette.to_vec());
    }
    let mut writer = encoder.write_header().unwrap();
    writer.write_image_data(samples).unwrap();
    writer.finish().unwrap();
    file
}

#[test]
fn a_png_file_of_any_colour_type_becomes_rgb_pixels() {
    use png::{BitDepth, ColorType};
    let red_and_blue = [255, 0, 0, 0, 0, 255];
    let grey = [7, 7, 7, 200, 200, 200];
    let rgba = [255, 0, 0, 255, 0, 0, 255, 0];
    let grey_16_with_alpha = [7, 0, 255, 255, 200, 0, 0, 0];
    let palette = [0, 0, 255, 255, 0, 0];
    let files = [
        (
            png_file(ColorType::Rgb, BitDepth::Eight, &red_and_blue, None),
            red_and_blue,
        ),
        (
            png_file(ColorType::Rgba, BitDepth::Eight, &rgba, None),
            red_and_blue,
        ),
        (
            png_file(ColorType::Grayscale, BitDepth::Eight, &[7, 200], None),
            grey,
        ),
        (
            png_file(
                ColorType::GrayscaleAlpha,
                BitDepth::Sixteen,
                &grey_16_with_alpha,
                None,
            ),
            grey,
        ),
        (
            png_file(ColorType::Indexed, BitDepth::Eight, &[1, 0], Some(&palette)),
            red_and_blue,
        ),
    ];
    for (number, (file, expected)) in files.iter().enumerate() {
        let picture = Picture::from_png(file).unwrap();
        assert_eq!(
            (picture.width(), picture.height(), picture.pixels()),
            (2, 1, &expected[..]),
            "file {number}"
        );
    }
}

#[test]
fn a_png_file_that_cannot_be_a_picture_is_refused() {
    // A valid PNG file whose side is longer than a store allows.
    let mut too_wide = Vec::new();
    let mut encoder = png::Encoder::new(&mut too_wide, 70_000, 1);
    encoder.set_color(png::ColorType::Grayscale);
    let mut writer = encoder.write_header().unwrap();
    writer.write_image_data(&[0; 70_000]).unwrap();
    writer.finish().unwrap();
    for file in [b"not a png file".to_vec(), too_wide] {
        assert!(matches!(
            Picture::from_png(&file),
            Err(Error::InvalidPicture(_))
        ));
    }
}

/// Positions inside the file of `two_frames.axs`: a header of 12 bytes, two table entries.
const ENTRY_0: usize = 12;
const ENTRY_1: usize = 12 + 64;
const PAYLOADS: usize = 12 + 2 * 64;

fn changed(change: impl FnOnce(&mut Vec<u8>)) -> Vec<u8> {
    let mut bytes = fixture("two_frames.axs");
    change(&mut bytes);
    bytes
}

fn length_of_payload_0(bytes: &[u8]) -> usize {
    u64::from_le_bytes(bytes[ENTRY_0 + 24..ENTRY_0 + 32].try_into().unwrap()) as usize
}

#[test]
fn a_table_that_breaks_a_rule_is_refused() {
    let cases: [(&str, Vec<u8>); 13] = [
        ("magic", changed(|b| b[0] = b'B')),
        ("version", changed(|b| b[4] = 2)),
        ("reserved field of the header", changed(|b| b[6] = 1)),
        ("frame count", changed(|b| b[8] = 3)),
        ("kind", changed(|b| b[ENTRY_0] = 2)),
        ("codec", changed(|b| b[ENTRY_0 + 1] = 9)),
        ("reserved field of a frame", changed(|b| b[ENTRY_1 + 2] = 1)),
        (
            "key frame with a base",
            changed(|b| b[ENTRY_0 + 4..ENTRY_0 + 8].fill(0)),
        ),
        ("base that is not earlier", changed(|b| b[ENTRY_1 + 4] = 1)),
        ("base of another size", changed(|b| b[ENTRY_1 + 8] = 32)),
        (
            "width of zero",
            changed(|b| b[ENTRY_0 + 8..ENTRY_0 + 12].fill(0)),
        ),
        ("payload offset", changed(|b| b[ENTRY_1 + 16] ^= 1)),
        ("bytes after the last payload", changed(|b| b.push(0))),
    ];
    for (rule, bytes) in cases {
        assert!(
            matches!(Store::open(&bytes), Err(Error::InvalidStore(_))),
            "{rule}"
        );
    }
    // A lossy base, and a lossy frame with a pixel hash.
    let lossy_base = changed(|b| {
        b[ENTRY_0 + 1] = 2;
        b[ENTRY_0 + 32..ENTRY_0 + 64].fill(0);
    });
    assert!(matches!(
        Store::open(&lossy_base),
        Err(Error::InvalidStore(_))
    ));
    let lossy_with_hash = changed(|b| b[ENTRY_0 + 1] = 2);
    assert!(matches!(
        Store::open(&lossy_with_hash),
        Err(Error::InvalidStore(_))
    ));
}

#[test]
fn a_chain_of_more_than_16_delta_frames_is_refused() {
    // Frame 1 of the fixture, repeated: each copy is a delta of the frame before it.
    let source = fixture("two_frames.axs");
    let delta_payload = &source[PAYLOADS + length_of_payload_0(&source)..];
    let chain = |deltas: usize| {
        let mut bytes = source[..ENTRY_1].to_vec();
        bytes[8..12].copy_from_slice(&(deltas as u32 + 1).to_le_bytes());
        let table_end = 12 + 64 * (deltas + 1);
        let payload_0 = table_end as u64;
        bytes[ENTRY_0 + 16..ENTRY_0 + 24].copy_from_slice(&payload_0.to_le_bytes());
        for index in 0..deltas {
            let mut entry = source[ENTRY_1..ENTRY_1 + 64].to_vec();
            entry[4..8].copy_from_slice(&(index as u32).to_le_bytes());
            let offset =
                payload_0 + (length_of_payload_0(&source) + index * delta_payload.len()) as u64;
            entry[16..24].copy_from_slice(&offset.to_le_bytes());
            bytes.extend_from_slice(&entry);
        }
        bytes.extend_from_slice(&source[PAYLOADS..PAYLOADS + length_of_payload_0(&source)]);
        for _ in 0..deltas {
            bytes.extend_from_slice(delta_payload);
        }
        bytes
    };
    let allowed = chain(16);
    let store = Store::open(&allowed).unwrap();
    assert_eq!(store.rebuild(16).unwrap(), store.rebuild(1).unwrap());
    assert!(matches!(
        Store::open(&chain(17)),
        Err(Error::InvalidStore(_))
    ));
}

/// The frames of a store from its first one to `last`, as rows that are kept apart.
fn frames_to<'a>(store: &Store<'a>, last: usize) -> Vec<Frame<'a>> {
    (0..=last)
        .map(|index| {
            let info = &store.frames()[index];
            Frame {
                codec: info.codec,
                width: info.width,
                height: info.height,
                pixels_sha256: info.pixels_sha256,
                payload: store.payload(index).unwrap(),
            }
        })
        .collect()
}

#[test]
fn frames_kept_apart_from_their_store_are_rebuilt_as_inside_it() {
    // A key frame and the 16 delta frames that a chain may have. Each changes one pixel, in
    // another tile than the frame before it.
    let mut pictures = vec![noise(96, 64, &mut Random(5))];
    for step in 1..=16 {
        let mut pixels = pictures[step - 1].pixels().to_vec();
        let at = (step % 3) * 32 * 3;
        pixels[at] = pixels[at].wrapping_add(1);
        pictures.push(Picture::new(96, 64, pixels).unwrap());
    }
    let bytes = store_of(&pictures, Codec::WebpLossless);
    let store = Store::open(&bytes).unwrap();
    assert_eq!(store.frames()[16].chain, 16);
    for last in [0, 1, 16] {
        assert!(rebuild_chain(&frames_to(&store, last)).unwrap() == pictures[last]);
    }
    let invalid = |chain: &[Frame<'_>]| match rebuild_chain(chain) {
        Err(Error::InvalidStore(rule)) => rule,
        other => panic!("{other:?}"),
    };
    assert_eq!(invalid(&[]), "a chain has no frame");
    let mut long = frames_to(&store, 16);
    long.push(long[16]);
    assert_eq!(invalid(&long), "a chain has more than 16 delta frames");
    let mut wide = frames_to(&store, 1);
    wide[1].width += 32;
    assert!(invalid(&wide).contains("different sizes"));
    let mut huge = frames_to(&store, 0);
    huge[0].width = 70_000;
    assert!(invalid(&huge).contains("65 535"));
    let mut lossy = frames_to(&store, 1);
    lossy[0].codec = Codec::WebpLossy;
    assert!(invalid(&lossy).contains("lossy"));

    // A delta frame on another base than its own does not give its pixels.
    let mut other = frames_to(&store, 2);
    other.remove(1);
    assert!(matches!(
        rebuild_chain(&other),
        Err(Error::DamagedFrame { frame: 1, .. })
    ));
    // A key frame whose payload is not an image file.
    let mut broken = frames_to(&store, 0);
    broken[0].payload = b"not an image";
    assert!(matches!(
        rebuild_chain(&broken),
        Err(Error::DamagedFrame { frame: 0, .. })
    ));

    // A rebuilt picture as one image file, exact in both lossless codecs.
    let picture = &pictures[16];
    assert!(Picture::from_png(&picture.to_file(Codec::Png).unwrap()).unwrap() == *picture);
    let file = picture.to_file(Codec::WebpLossless).unwrap();
    let key = Frame {
        payload: &file,
        ..frames_to(&store, 16)[16]
    };
    assert!(rebuild_chain(&[key]).unwrap() == *picture);
    assert!(matches!(
        picture.to_file(Codec::WebpLossy),
        Err(Error::InvalidPicture(_))
    ));
}

#[test]
fn frames_that_are_encoded_already_make_the_same_store_again() {
    // Key frames, delta frames, a lossy frame and pictures of another size.
    let pictures = session(11, &[3, 4, 1, 5, 0, 2, 6, 7]);
    let mut writer = StoreWriter::new(Codec::WebpLossless).unwrap();
    for picture in &pictures {
        writer.push(picture).unwrap();
    }
    writer.push_lossy(&pictures[0], 80).unwrap();
    writer.push(&pictures[1]).unwrap();
    let bytes = writer.finish().unwrap();
    let store = Store::open(&bytes).unwrap();
    assert!(store.frames().iter().any(|frame| frame.base.is_some()));

    let frames = frames_to(&store, store.frames().len() - 1);
    let mut again = StoreWriter::new(Codec::WebpLossless).unwrap();
    for (index, frame) in frames.iter().enumerate() {
        let on_previous = store.frames()[index].base.is_some();
        assert_eq!(again.push_frame(frame, on_previous).unwrap(), index);
    }
    assert!(again.finish().unwrap() == bytes);

    // A picture after such a frame is a key frame: the writer does not know its pixels.
    let mut mixed = StoreWriter::new(Codec::WebpLossless).unwrap();
    mixed.push_frame(&frames[0], false).unwrap();
    mixed.push(&pictures[0]).unwrap();
    let mixed = mixed.finish().unwrap();
    let mixed = Store::open(&mixed).unwrap();
    assert_eq!(mixed.frames()[1].base, None);
    assert!(mixed.rebuild(0).unwrap() == pictures[0] && mixed.rebuild(1).unwrap() == pictures[0]);

    // A delta frame needs the frame before it; a table that breaks a rule is refused at the end.
    let mut first = StoreWriter::new(Codec::WebpLossless).unwrap();
    assert!(matches!(
        first.push_frame(&frames[0], true),
        Err(Error::InvalidStore(_))
    ));
    let delta = store
        .frames()
        .iter()
        .position(|frame| frame.base.is_some())
        .unwrap();
    let mut wrong = StoreWriter::new(Codec::WebpLossless).unwrap();
    wrong.push_lossy(&pictures[delta - 1], 80).unwrap();
    wrong.push_frame(&frames[delta], true).unwrap();
    assert!(matches!(wrong.finish(), Err(Error::InvalidStore(_))));
}

#[test]
fn a_damaged_frame_is_refused_when_it_is_rebuilt() {
    let source = fixture("two_frames.axs");
    let patches = PAYLOADS + length_of_payload_0(&source);
    let damaged_frame =
        |bytes: &[u8], index: usize| match Store::open(bytes).unwrap().rebuild(index) {
            Err(Error::DamagedFrame { frame, reason }) => (frame, reason),
            other => panic!("{other:?}"),
        };
    // A wrong pixel hash.
    let bytes = changed(|b| b[ENTRY_0 + 32] ^= 1);
    assert_eq!(damaged_frame(&bytes, 0).0, 0);
    assert_eq!(
        damaged_frame(&bytes, 1).0,
        0,
        "the base is checked when a delta is rebuilt"
    );
    // Patches that break the grid rules: x is at byte 4 of the list, y at 8, width at 12.
    for (rule, at, value) in [
        ("x is not on the grid", patches + 4, 16),
        ("the patch leaves the picture", patches + 4, 64),
        ("the patch ends inside a tile", patches + 12, 16),
    ] {
        let bytes = changed(|b| b[at] = value);
        let (frame, reason) = damaged_frame(&bytes, 1);
        assert_eq!(frame, 1, "{rule}");
        assert!(reason.contains("patch"), "{rule}: {reason}");
    }
    // An image file of another size than its frame says.
    let bytes = changed(|b| {
        b[ENTRY_0 + 8] = 32;
        b[ENTRY_1 + 8] = 32;
    });
    assert_eq!(damaged_frame(&bytes, 0).0, 0);
}

#[test]
fn a_cut_or_changed_store_gives_an_error_and_never_a_crash() {
    let mut random = Random(11);
    let first = noise(40, 40, &mut random);
    let pictures = [first.clone(), with_rectangle(&first, &mut random)];
    for codec in [Codec::Png, Codec::WebpLossless] {
        let bytes = store_of(&pictures, codec);
        let rebuild_all = |bytes: &[u8]| {
            Store::open(bytes).and_then(|store| store.pictures().collect::<Result<Vec<_>, _>>())
        };
        assert!(rebuild_all(&bytes).is_ok());
        for length in 0..bytes.len() {
            assert!(rebuild_all(&bytes[..length]).is_err(), "cut at {length}");
        }
        for at in 0..bytes.len() {
            let mut changed = bytes.clone();
            changed[at] ^= 0x55;
            // Wrong pixels never come back: a changed byte is seen by a rule, by the decoder of
            // the image file or by the pixel hash. A byte that the decoder does not use (a
            // checksum of the image file, for example) leaves the pixels as they were.
            if let Ok(rebuilt) = rebuild_all(&changed) {
                assert!(rebuilt == pictures, "{codec:?}: byte {at}");
            }
        }
    }
}
