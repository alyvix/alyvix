# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""What a session does for an editor that draws a vision object: the boxes that a picture
proposes, and one try of the components on a picture, before the test case is saved.

Both work on PNG bytes and start no browser. They raise `VisionFailure`, whose message is
written for the user.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from alyvix._native import Picture
from alyvix.cv import search
from alyvix.cv.errors import VisionFailure
from alyvix.ocr import Rect
from alyvix.testcase import pictures

type _Json = dict[str, Any]


def suggest(image: bytes, scaling_factor: float) -> _Json:
    """The result of `vision.suggest`: the boxes that the picture proposes for components."""
    boxes = search.proposals(search.screenshot(image), scaling_factor)
    return {"boxes": [_rect(box) for box in boxes]}


def templates(
    components: Sequence[Mapping[str, Any]],
    definition: Picture | None,
    stored: Callable[[str], bytes | None],
) -> search.Templates:
    """The templates of a try: the box of each image component cut from `definition`, the
    picture the components were drawn on, as `save` would write it; without that picture,
    and for a box that is not whole on it, the template that the test case has (`stored`)."""
    cuts: dict[str, bytes] = {}
    if definition is not None:
        for component in components:
            image = component.get("image")
            part = None if image is None else pictures.cut(definition, component["rect"])
            if image is not None and part is not None:
                cuts[image["template"]] = pictures.png_of(part)

    def give(name: str) -> bytes:
        data = cuts.get(name) or stored(name)
        if data is None:
            raise VisionFailure(
                "template_missing",
                f"The template '{name}' is not among the templates of the test case.",
            )
        return data

    return give


def detect(
    components: Sequence[Mapping[str, Any]],
    image: bytes,
    given: search.Templates,
    scaling_factor: float,
) -> _Json:
    """The result of `vision.test`: one look for the object on a picture. `components`
    follow the config schema of `vision.object`.

    The object is found when a place of the main has all its subs. When it is not, the
    matches are those of the first place of the main, so the host can show which sub is
    missing there."""
    began = time.perf_counter()
    group = search.object_of(components, given)
    found = search.find_object(search.screenshot(image), [group], scaling_factor)
    places = found.groups[0]
    main = found.appeared[0] if found.appeared is not None else (places[0] if places else None)
    matches = [_match(components[0], None if main is None else main.place)]
    for index, sub in enumerate(components[1:]):
        match = _match(sub, None if main is None else main.subs[index])
        if main is not None and sub["type"] == "text":
            match["text"] = search.text_of(main.readings[index], sub)
        matches.append(match)
    return {
        "found": found.appeared is not None,
        "matches": matches,
        "duration_ms": round((time.perf_counter() - began) * 1000, 1),
    }


def _match(component: Mapping[str, Any], place: Rect | None) -> _Json:
    match: _Json = {"component_id": component["id"], "found": place is not None}
    if place is not None:
        match["rect"] = _rect(place)
    return match


def _rect(rect: Rect) -> _Json:
    x, y, width, height = rect
    return {"x": x, "y": y, "width": width, "height": height}
