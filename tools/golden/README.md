<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# The golden corpus

The vision of Alyvix must find what Alyvix 4 finds. The golden corpus is how that is checked:
a set of screenshots and of things to look for, with the answers that the Alyvix 4 engine gave.
The new engine is run on the same input and must give the same answers.

```mermaid
flowchart LR
    PAGES["pages/*.html"]
    BUILD["build_corpus.py"]
    SCREENS["corpus/screens/*.png"]
    DEFINITIONS["corpus/definitions.json"]
    GOLDEN["alyvix4_golden.py"]
    ALYVIX4["Alyvix 4: EngineManager.worker"]
    EXPECTED["corpus/expected.json"]
    CONTOURS["alyvix4_contours.py"]
    CONTOURING["Alyvix 4: ContouringManager"]
    EXPECTED_CONTOURS["corpus/expected_contours.json"]
    TEST["alyvix-vision: tests/golden.rs"]
    VISION["alyvix-vision: find_object, ImageSearch, RectangleSearch, OcrEngine, auto_contour"]
    KERNELS["Kernels: ax_match_template, ax_find_rectangles, ax_ocr_words, ax_auto_contour"]
    LANGUAGE["alyvix/ocr/tessdata/eng.traineddata"]
    PAGES -->|"opened in the headless browser"| BUILD
    BUILD -->|"one screenshot for each page state"| SCREENS
    BUILD -->|"boxes of the marked elements, as Alyvix 4 objects"| DEFINITIONS
    SCREENS -->|"every screenshot"| GOLDEN
    DEFINITIONS -->|"every definition"| GOLDEN
    GOLDEN -->|"looks for one object in one picture"| ALYVIX4
    ALYVIX4 -->|"found or not, places, texts"| GOLDEN
    GOLDEN -->|"writes the answers"| EXPECTED
    SCREENS -->|"every screenshot"| CONTOURS
    DEFINITIONS -->|"the scaling of the corpus"| CONTOURS
    CONTOURS -->|"contours one picture with one parameter set"| CONTOURING
    CONTOURING -->|"boxes of pictures, rectangles, text"| CONTOURS
    CONTOURS -->|"writes the boxes"| EXPECTED_CONTOURS
    SCREENS -->|"pixels"| TEST
    DEFINITIONS -->|"what to look for"| TEST
    EXPECTED -->|"what must be found"| TEST
    EXPECTED_CONTOURS -->|"parameter sets, boxes that must be seen"| TEST
    LANGUAGE -->|"language data of the OCR engine"| TEST
    TEST -->|"calls"| VISION
    VISION -->|"calls"| KERNELS
```

*How the corpus is made and used. The three tools on the left run by hand, when the corpus
changes. The test on the right runs with every build, on every system, and reads only the
files of `corpus/`.*

## What is in it

| Part | Content |
| --- | --- |
| `pages/` | Web pages written for the corpus: a sign-in page, a dashboard, a list, a form. An element that a definition uses carries a `data-g` attribute |
| `corpus/screens/` | 6 screenshots, 1280 x 800 at a scaling of 100 %: the four pages, the dashboard with alerts, and the list under a dialog |
| `corpus/definitions.json` | 68 definitions in the object format of Alyvix 4, each with the name of the screenshot it was drawn on |
| `corpus/expected.json` | 408 results: every definition on every screenshot, as Alyvix 4 answered, with the versions of its libraries |
| `corpus/expected_contours.json` | 12 results: the boxes that the contouring of Alyvix 4 sees on every screenshot with each of two parameter sets, with the versions of its libraries |

The definitions:

- 27 with image components: single pictures, some with a low likelihood or without the colour
  check, some with image or rectangle subs, two with more than one group;
- 20 with rectangle components: single rectangles of many sizes, some with subs;
- 21 with a text sub below an image main: regular expressions, numbers, and plain reading,
  two of them with a region without limit on one side and one that reads the whole
  screenshot.

Some definitions are there for one rule of Alyvix 4:

| Definition | Rule |
| --- | --- |
| `image_alerts_number`, `image_badge_late` | A place with the same shape and other colours is dropped by the colour check |
| `image_close_boxes`, `rectangle_close_boxes` | Of results closer than a distance (half the size plus 20 pixels) only the first is kept: 4 of 8 equal boxes |
| `rectangle_faint_box` | The thresholds of the edge search follow the median of the picture: outlines with little contrast are not seen |
| `image_three_groups` | An object appears only when every group is found |
| `text_whole_screen` | Tesseract gets the picture in the colour order and at the resolution of Alyvix 4: on a long text another order or resolution changes the words |

A result of `expected.json` holds, for each group, every main component that was found, with
its place and, for an image, its score, and the first sub of each kind found for that main.
The score is the only value that Alyvix 4 does not keep: the tool reads it again at the place
found, with the same OpenCV call. Scores are compared within 0.0001, because Alyvix 4 itself
does not give the same last digits on two machines.

The contouring of Alyvix 4 (`ContouringManager`) proposes boxes in the editor.
`expected_contours.json` holds its parameter sets and, for each
screenshot and set, the boxes of pictures, of rectangles and of text, in the order of Alyvix 4:

| Parameter set | Scaling factor | Where Alyvix 4 uses it |
| --- | --- | --- |
| `editor` | The one of the corpus (1) | The editor, on the screenshot it shows |
| `editor_at_125` | 1.25 | The editor on a screen at 125 %: the picture is made smaller first |

All callers of Alyvix 4 give `ContouringManager` the same values; only the scaling factor
differs.

## What checks it

| Check | Reads | Where |
| --- | --- | --- |
| Every main component on the whole screenshot, with `ImageSearch` and `RectangleSearch`: the same places in the same order, and the same scores | The whole corpus | `native/crates/alyvix-vision/tests/golden.rs`, with `cargo test` |
| Every object with `find_object`: for each group the same mains, for each main the subs that Alyvix 4 kept (by `index_in_group`), and the same "appeared" | The whole corpus | The same file |
| Text subs read by the engine of `find_object`: the words of the region are the text Alyvix 4 read, and the place Alyvix 4 kept comes from their rectangles | The whole corpus, with the English language data of the package | The same file |
| The boxes of the contouring, with `auto_contour`: the parameter sets of the corpus are `CONTOUR_PARAMETERS`, and the boxes are the same | `screens/`, `expected_contours.json` | The same file |

The test decides a text sub only as far as it can without the Python patterns: a reading
without a pattern is found at the rectangle around its words, as in Alyvix 4. Whether a
regular expression or a number is found, and which word an expression finds, come from Python
`re`; the test takes them from what Alyvix 4 kept, after it checked the words and the place.
The patterns themselves are checked with the Python code that applies them.

A second corpus, of desktop screenshots, is not published. On a machine that has it, set
`ALYVIX_GOLDEN_LOCAL_CORPUS` to its folder and the same test also compares it; its contouring
is compared when the folder has an `expected_contours.json`.

## Changing the corpus

A screenshot depends on the fonts and on the browser of the machine that takes it, so the
files in the repository are the corpus: it is not built again by the tests.

```sh
python tools/golden/build_corpus.py tools/golden/corpus
python -B tools/golden/alyvix4_golden.py <Alyvix 4 source folder> tools/golden/corpus
python -B tools/golden/alyvix4_contours.py <Alyvix 4 source folder> tools/golden/corpus
```

- `build_corpus.py` runs in the development environment of this repository (it uses the
  browser of the web tests). Add a page or an element to `pages/`, and a definition to the
  script.
- `alyvix4_golden.py` needs a Python that has the dependencies of Alyvix 4 (OpenCV, NumPy, the
  Tesseract binding) and the source folder of Alyvix 4, which it only reads. The expected
  results in the repository were written with OpenCV 4.13.0 and Tesseract 5.5.2 on Windows.
- `alyvix4_contours.py` needs the same Python (OpenCV and NumPy are enough) and writes
  `expected_contours.json`. It reads the screenshots and the scaling of `definitions.json`.
- Always run the two Alyvix 4 tools after the first: an expected result is never written by
  hand.

## Not in the corpus

- The date logics of text: they compare with the time of the run.
- Text maps, arguments in regular expressions, and encrypted text.
- Scaling factors other than 100 %.
