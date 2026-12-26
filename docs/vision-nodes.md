<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Vision nodes

The nodes that look at pictures of the page: searches of images, rectangles and texts, and how a
search on the page is timed.

```mermaid
flowchart TB
    NODES["nodes/vision.py: the vision nodes"]
    FACADE["cv/facade.py: alyvix.cv for the code"]
    CHECK["flow/validation.py: check"]
    subgraph cv ["alyvix.cv"]
        PAGE["page.py: watch, the time of a change"]
        SEARCH["search.py: object_of, find_object, find_image, find_rectangles, read_text, text_rule"]
        ERRORS["errors.py: VisionFailure, VisionNotFound"]
    end
    OCR["alyvix.ocr: scrape, find, number_of, date_of, time_of, language"]
    ACTIONS["web/actions.py: page_picture, click_at, move_to, drag, type_keys"]
    SESSION["web/session.py: WebSession.template, definition, frames"]
    NATIVE["alyvix._native: Screenshot, ImageSearch, RectangleSearch, find_object, read_words"]
    CHECK -->|"text main, region, text settings, template names of the archive"| OCR
    NODES -->|"a search on a given picture: once"| SEARCH
    NODES -->|"a search on the page: until found or the time limit"| PAGE
    FACADE -->|"the same searches, as detail spans of the code node"| PAGE
    PAGE -->|"a PNG of the page, in device pixels"| ACTIONS
    PAGE -->|"each picture"| SEARCH
    PAGE -->|"the frames of the screencast, with their times"| SESSION
    PAGE -->|"Screenshot.from_jpeg: a frame to search"| NATIVE
    NODES -->|"the definition screenshot of the node: size, capture context"| SESSION
    SEARCH -->|"the PNG of a template, by its name"| SESSION
    SEARCH -->|"searches and words; the GIL is released"| NATIVE
    NATIVE -->|"each reading of a text sub: words, region, area"| SEARCH
    SEARCH -->|"the rule of the text: place and value, or not found"| OCR
    NODES -->|"points and rectangles of the picture"| ACTIONS
    SEARCH -->|"raises, with a message for the user"| ERRORS
```

*The vision layer. A vision node looks at a picture of the page (`web.screenshot`, or the
`image` input) and never at the screen of the machine. Without an `image` input, the node
watches the current page until it finds what it looks for, and fails with `vision_not_found`
at the time limit of the node; with an `image` input it looks once. The
templates of a test case are its assets (`assets/templates/<name>` in the archive): a template is
never read from another path of the machine, and `alyvix validate` refuses a `vision.object`
whose template is not in the archive. A `save` of a session cuts the template of each image
component from the definition screenshot of its node (`pictures.cut_templates`), so an editor
sends boxes and no pictures. The meaning of a text (`read`, `check` against a pattern,
`extract` of a number, a date, a time or the first group of a pattern) is the Python code of
Alyvix 3, moved to `alyvix.ocr` with its oddities and a comment on each. No message for the user
names OpenCV, Tesseract or the native code: a failure of the kernels is a `vision_failed` with a
plain message, and its details go to the technical log.*

- **Pixels of the picture, pixels of the page.** A picture of the page has the pixels of the
  device: with `device_scale_factor` 2, a viewport of 400 by 200 is a picture of 800 by 400.
  Every rectangle and point of a vision node is in the pixels of the picture. The mouse of the
  browser works in CSS pixels, so `vision.click_at`, `move_to` and `drag` divide a point by the
  device scale factor before they move the mouse. The searches get the same factor as their
  scaling factor, which widens the distance under which Alyvix 3 drops a result near an earlier
  one.
- **vision.object.** The `components` of its config are the main (an image or a rectangle,
  never a text) and its subs, each with a `region` around the main. The rectangles of the
  config are in the definition picture: a region is placed where it is with respect to the
  main.
- **The outputs of vision.object.** The place where a component was found is its *area*
  (a rectangle of the picture), whatever the type of the component is: `main_area` and
  `main_point` for the main, `<id>_area` and `<id>_point` for each sub. Only a text has
  something that was read, so only a text sub has `<id>_scraped`, the whole text read in its
  region, and in the mode `extract` also `<id>_extracted`, the value taken from that text; an
  image or a rectangle sub has neither. The lists `sub_areas`, `sub_points` and `sub_scraped`
  have one entry for each sub, in the order of the subs, so that a position is the same sub
  in the three of them: in `sub_scraped` a sub that is not a text has an empty entry.
- **Version 1 of vision.object** named the areas `main_rect`, `sub_rects` and `<id>_rect`, and
  gave every sub one output `<id>_text`: empty for a sub that is no text, and the extracted
  value in the mode `extract`. A test case of that version is brought to this one when it is
  loaded (`alyvix/testcase/migrations.py`): its edges follow the new names. An edge from the
  text of a sub that is no text is taken away, and the input at its end keeps the empty text
  as its own value: that is what the output always gave, so the test case does what it did.
  An edge from `sub_texts` now starts at `sub_scraped`, which gives the text read also for a
  sub in the mode `extract`.
- **Detections.** `appear` waits until the object is on the page. `disappear` and
  `appear_disappear` wait until it is there and then until it is gone, within the same time
  limit; an object that stays fails with `vision_not_gone`, and the outputs are those of the
  object as it appeared. Only `appear` can look at a given picture.
- **The picture the object was drawn on.** A `vision.object` with a `screenshot_id` is
  compared with its definition screenshot (`assets/screenshots/index.json`): a picture of
  another size, or a page with another device scale factor, fails with
  `screenshot_geometry_mismatch` in place of "not found". Another browser engine, operating
  system, colour scheme or locale than the capture context only writes a warning into the log
  of the run.
- **vision.read_text.** `mode` is `read` (the text), `check` (the text matches `pattern`) or
  `extract` (`extract`: `number`, `date`, `time` or `pattern_group`; the output `value`). On the
  page, the node waits until the reading is found: a check that matches, a value that could be
  extracted.
- **vision.type_keys.** It types into the element that has the focus (`text`, then `key`). A
  secret, or a text marked `sensitive`, is kept out of the artifacts as `web.type` does: the
  focused element is covered in later pictures and shows dots while a video or a trace is
  recorded, and the text is a private text of the session.

## When the page showed it

```mermaid
sequenceDiagram
    participant NODE as nodes/vision.py
    participant WATCH as cv/page.py watch
    participant SESSION as WebSession
    participant BROWSER as Browser page
    NODE->>WATCH: watch(search, time limit)
    WATCH->>SESSION: frames()
    SESSION->>BROWSER: start the screencast
    loop until a lossless picture shows it, or the time limit
        BROWSER-->>SESSION: a frame (JPEG, time of the change) when the picture changes
        WATCH->>SESSION: page_picture (lossless PNG, secrets covered)
        SESSION-->>WATCH: the picture
        WATCH->>WATCH: search the picture
        WATCH->>SESSION: wait for a frame that differs, at most half a second
    end
    WATCH->>WATCH: _changed_at, the first frame that shows it
    WATCH-->>NODE: Watched(found, at_ms, accuracy_ms)
    NODE->>NODE: measure = at_ms - start of the node
```

*How a search on the page is timed. The lossless pictures decide: the search is found, or
gone, when a lossless picture says so, and the places and texts come from that picture. The
frames of the browser screencast only say when. A frame comes when the picture of the page
changes and carries the time of the change, so the first frame that shows what the picture
showed gives the time within one frame period (17 ms in Chromium, 40 ms in the other
browsers); `watch` finds it by halving the frames between the last picture without the change
and the first with it.*

- **The measure** of a search on the page is the time from the start of the node until the
  page showed what was found, not the time the node took to see it. For `disappear` it runs
  from the moment the object appeared until it was gone; for `appear_disappear` from the
  start of the node until it was gone. The attribute `accuracy_ms` of the span says how
  exact the measure is, more or less.
- **Found or not.** A search on the page that finds nothing fails with `vision_not_found`
  when its time ends. A search of a given picture (the input `image`) looks once and ends
  well also with nothing found, so the span of every search that ended has the attribute
  `found`, with the value of the output `found` (`matched` for `vision.read_text`).
- **How well a template matched.** The span of `vision.find_image` has the attributes `score`
  and `threshold`; the span of `vision.object` has `score_<component id>` for each image
  component that was searched (a sub is searched only around a place of its main). A score
  goes from 0 to 1 and is the best of the look that counts: the one that found, the last one
  before the time ran out, or the one in which the object appeared for `disappear` and
  `appear_disappear`. It is there also when nothing was found, and so says how far a template
  is from its threshold on another machine. The score is taken before the check of the
  colours (`colors`): a template with a score at or over its threshold is still not found
  when its colours are different. A rectangle, a text and `vision.read_text` have no score: they are
  found or not, without a degree.
- **Without a usable frame** the time is the one of Alyvix 3 for pictures taken one after
  the other: the middle between the last picture without the change and the first with it,
  more or less half of the time between them. This happens when no frame shows the change
  (a frame is a JPEG picture and differs from a lossless one at sharp edges), when the device
  scale factor is not 1 (the frames are then smaller than a picture), and when the browser
  gives no screencast.
- **A still page costs little.** After a picture without the change, `watch` waits for a
  frame that differs from the one the page showed before, and looks again after half a
  second anyway. A picture makes the browser send frames by itself; they have the bytes of
  the frame before them and are no reason to look again.
- **A frame is never stored or shown.** It is not masked as a picture is, so it stays in
  memory while the node watches. A video or a trace of the run goes on while the frames are
  read.

From a code node, the same searches are functions of `alyvix.cv`; each call on the page is a
detail span of the node:

```python
from alyvix import cv, web

web.goto("https://shop.example/orders")
order = cv.find_object(components)  # the components of a vision.object config
cv.click_at(rect=order.place)
reading = cv.read_text(region=(140, 64, 330, 56), mode="extract", extract="number")
print(reading.extract_text)  # "4521"
```

`cv.find_image(template_image, image=None, *, region=None, threshold=0.7, colors=True)` (the
template as the bytes of a PNG; each place with its score) and
`cv.find_rectangles(...)` give every place they found; with `image` (the bytes of a PNG) they
look once and do not wait. `cv.move_to`, `cv.drag` and `cv.type_keys` do what their nodes do. A
failure raises `cv.VisionFailure`, and a search that found nothing in time raises
`cv.VisionNotFound`.
