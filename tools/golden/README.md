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
    PYTEST["tests/test_vision_golden.py"]
    CV["alyvix.cv.search.find_object, decided by alyvix.ocr"]
    TEXTTOOL["alyvix4_text.py"]
    TEXTMANAGER["Alyvix 4: TextManager, clock frozen"]
    TEXTCASES["text_cases.json"]
    TEXTTEST["tests/test_ocr_alyvix4.py"]
    OCR["alyvix.ocr: scrape, find, build_regexp, get_date_str, get_hour_str"]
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
    SCREENS -->|"pixels"| PYTEST
    DEFINITIONS -->|"what to look for"| PYTEST
    EXPECTED -->|"what must be found, read and recorded"| PYTEST
    PYTEST -->|"calls"| CV
    CV -->|"the bindings of alyvix._native"| VISION
    TEXTTOOL -->|"words of a table, at a fixed time"| TEXTMANAGER
    TEXTMANAGER -->|"places, texts, values, patterns, dates"| TEXTTOOL
    TEXTTOOL -->|"writes the inputs and the answers"| TEXTCASES
    TEXTCASES -->|"the same words and the same time"| TEXTTEST
    TEXTTEST -->|"calls"| OCR
```

*How the corpus is made and used. The four tools run by hand, when the corpus changes. The
tests run with every build: the Rust test on every system, the two Python tests with `pytest`.
They read only the files of `corpus/` and `text_cases.json`.*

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
| The boxes of the contouring, with `auto_contour`: the parameter sets of the corpus are `CONTOUR_PARAMETERS`, and the boxes are the same | `screens/`, `expected_contours.json` | The same file, and `tests/test_vision.py` for the binding |
| Every object through Python, with `alyvix.cv.search.find_object` and the text subs decided by `alyvix.ocr`: the same "appeared", the same mains and subs, for a text sub the text that was read, the extracted value and `check`, and the records `text` and `extract` of an object that appeared | The whole corpus | `tests/test_vision_golden.py`, with `pytest` |
| The text logic of `alyvix.ocr` on words that are not read: the tolerant patterns of the maps, dates and times, maps, numbers, the date logics, patterns, and the rectangle around the words | `text_cases.json` | `tests/test_ocr_alyvix4.py`, with `pytest` |

The Rust test decides a text sub only as far as it can without the Python patterns: a reading
without a pattern is found at the rectangle around its words, as in Alyvix 4. Whether a
regular expression or a number is found, and which word an expression finds, come from Python
`re`; the Rust test takes them from what Alyvix 4 kept, after it checked the words and the
place. `tests/test_vision_golden.py` decides them with `alyvix.ocr`, the Python code that a run
uses, and must give what Alyvix 4 kept. Each test fails when it compares fewer results than
the corpus holds (for the public corpus: 426 mains, 107 subs, 47 readings, 282 objects of
which 126 with text, 132 records).

A second corpus, of desktop screenshots, is not published. On a machine that has it, set
`ALYVIX_GOLDEN_LOCAL_CORPUS` to its folder and the Rust test and `tests/test_vision_golden.py`
also compare it; its contouring is compared when the folder has an `expected_contours.json`.

### The text logic and its clock

`text_cases.json` holds a table of words with what the text logic of Alyvix 4
(`TextManager` in `alyvix/core/engine/text.py`) decided for them: the tolerant pattern of a
map key (`regexps`), the date and the time found in a text (`dates`), and readings of words
placed in a region (`readings`: a pattern, a map, a number or date logic, or plain reading).
`alyvix4_text.py` writes it. The words are not read by Tesseract: the tool replaces the
Tesseract binding of `text.py` with one that gives the words of the table, in the pixels of
the picture that Alyvix 4 makes twice as large.

The date logics compare with the time of the run, so the clock is frozen: the tool replaces
the `datetime` module that `text.py` imported with one whose `datetime.now()` gives `NOW`
(2026-12-08 12:34:56.789), and the file keeps that time. `tests/test_ocr_alyvix4.py` gives the
same time to `alyvix.ocr` through its `now` parameter, so nothing is patched in the code that
runs. A case where Alyvix 4 stops with an exception (a date that does not exist, a pattern
that is not valid) is kept with the name of the exception, and `alyvix.ocr` must raise there
too.

## Changing the corpus

A screenshot depends on the fonts and on the browser of the machine that takes it, so the
files in the repository are the corpus: it is not built again by the tests.

```sh
python tools/golden/build_corpus.py tools/golden/corpus
python -B tools/golden/alyvix4_golden.py <Alyvix 4 source folder> tools/golden/corpus
python -B tools/golden/alyvix4_contours.py <Alyvix 4 source folder> tools/golden/corpus
python -B tools/golden/alyvix4_text.py <Alyvix 4 source folder> tools/golden/text_cases.json
```

- `build_corpus.py` runs in the development environment of this repository (it uses the
  browser of the web tests). Add a page or an element to `pages/`, and a definition to the
  script.
- `alyvix4_golden.py` needs a Python that has the dependencies of Alyvix 4 (OpenCV, NumPy, the
  Tesseract binding) and the source folder of Alyvix 4, which it only reads. The expected
  results in the repository were written with OpenCV 4.13.0 and Tesseract 5.5.2 on Windows.
- `alyvix4_contours.py` needs the same Python (OpenCV and NumPy are enough) and writes
  `expected_contours.json`. It reads the screenshots and the scaling of `definitions.json`.
- `alyvix4_text.py` needs the same Python as `alyvix4_golden.py`. Add words or texts to its
  tables, not to `text_cases.json`.
- Always run the Alyvix 4 tools after the first: an expected result is never written by
  hand.

## Not in the corpus

- The date logics of text and text maps: they are in `text_cases.json` instead.
- Arguments in regular expressions, and encrypted text.
- Scaling factors other than 100 %.
