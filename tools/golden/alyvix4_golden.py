# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Ask the Alyvix 4 engine what it finds, and write that down.

For every definition of a corpus and every screenshot, the tool calls the function of
Alyvix 4 that looks for an object in one picture (`EngineManager.worker`) and stores the
answer in `expected.json`. Nothing of the result is computed here, except the score of an image
match, which Alyvix 4 does not keep: it is read again with the same OpenCV call.

The tool must run with a Python that has the dependencies of Alyvix 4 (OpenCV, the Tesseract
binding). Alyvix 4 is used from its source folder, which is only read: no bytecode is written.

Usage: python -B tools/golden/alyvix4_golden.py <Alyvix 4 source folder> tools/golden/corpus
"""

from __future__ import annotations

import base64
import copy
import json
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True


def number(value: Any) -> int:
    return int(value)  # results of Alyvix 4 are NumPy integers


def score_at(gray_screen: Any, gray_template: Any, x: int, y: int, cv2: Any) -> float | None:
    height, width = gray_template.shape
    window = gray_screen[y : y + height, x : x + width]
    if window.shape != gray_template.shape:
        return None
    return round(float(cv2.matchTemplate(window, gray_template, cv2.TM_CCOEFF_NORMED)[0][0]), 6)


def component(found: Any) -> dict[str, Any]:
    kinds = {"I": "image", "R": "rectangle", "T": "text"}
    result: dict[str, Any] = {
        "type": kinds[found.type],
        "index_in_group": number(found.index_in_group),
        "x": number(found.x),
        "y": number(found.y),
        "width": number(found.w),
        "height": number(found.h),
    }
    if found.type == "T":
        result["scraped_text"] = found.scraped_text
        result["extract_text"] = found.extract_text
        result["check"] = bool(found.check)
    return result


def run(alyvix4: Path, corpus: Path) -> None:
    sys.path.insert(0, str(alyvix4))
    import cv2
    import numpy
    from alyvix.core.engine import EngineManager
    from alyvix.tools.screen import ScreenManager

    document = json.loads((corpus / "definitions.json").read_text(encoding="utf-8"))
    resolution = document["resolution"]
    size, _, scaling = resolution.partition("@")
    width, _, height = size.partition("*")

    # Alyvix 4 picks the component of an object by the screen of the machine. The corpus says
    # which screen it was made for, on any machine.
    ScreenManager.get_resolution = lambda self: (int(width), int(height))
    ScreenManager.get_scaling_factor = lambda self: int(scaling) / 100

    screen_files = sorted(path.name for path in (corpus / "screens").glob("*.png"))
    pictures = {name: (corpus / "screens" / name).read_bytes() for name in screen_files}
    decoded = {
        name: cv2.imdecode(numpy.frombuffer(data, numpy.uint8), cv2.IMREAD_COLOR)
        for name, data in pictures.items()
    }

    results = []
    for definition in document["definitions"]:
        groups = definition["object"]["components"]["groups"]
        definition_screen = base64.b64encode(pictures[definition["screen"]]).decode("ascii")
        for screen_name in screen_files:
            # The engine changes the object it is given, so every call gets its own copy.
            alyvix_object = copy.deepcopy(definition["object"])
            alyvix_object["components"] = {
                resolution: {"groups": copy.deepcopy(groups), "screen": definition_screen}
            }
            alyvix_object["run"] = {}
            result: dict[str, Any] = {"definition": definition["id"], "screen": screen_name}
            try:
                engine = EngineManager({definition["id"]: alyvix_object})
                engine.worker(decoded[screen_name], int(scaling) / 100)
            except Exception as error:
                # Kept as a result: the new engine has to know where Alyvix 4 fails.
                result["error"] = type(error).__name__
                results.append(result)
                continue

            gray_screen = cv2.cvtColor(decoded[screen_name], cv2.COLOR_BGR2GRAY)
            matches = []
            for main_found, subs_found in engine._components_found:
                main_result = component(main_found)
                if main_found.type == "I":
                    box = next(
                        b
                        for b in engine._object_definition["boxes"]
                        if b["is_main"] and b["group"] == main_found.group
                    )
                    template = cv2.cvtColor(
                        engine._screen[
                            box["y"] : box["y"] + box["h"], box["x"] : box["x"] + box["w"]
                        ],
                        cv2.COLOR_BGR2GRAY,
                    )
                    main_result["score"] = score_at(
                        gray_screen, template, main_result["x"], main_result["y"], cv2
                    )
                matches.append(
                    {
                        "group": number(main_found.group),
                        "main": main_result,
                        "subs": [component(sub) for sub in subs_found],
                    }
                )
            result["appeared"] = bool(engine._objects_appeared)
            result["matches"] = matches
            if engine._objects_appeared:
                result["text"] = engine._result.records["text"]
                result["extract"] = engine._result.records["extract"]
            results.append(result)

    expected = {
        "written_by": {
            "engine": "Alyvix 4, EngineManager.worker",
            "opencv": cv2.__version__,
            "tesseract": _tesseract_version(),
        },
        "results": results,
    }
    (corpus / "expected.json").write_text(
        json.dumps(expected, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    appeared = sum(1 for r in results if r.get("appeared"))
    errors = sum(1 for r in results if "error" in r)
    print(f"{len(results)} results: {appeared} appeared, {errors} errors")


def _tesseract_version() -> str:
    import tesserocr

    return str(tesserocr.tesseract_version()).splitlines()[0]


if __name__ == "__main__":
    # Alyvix 4 changes the working folder when it is imported.
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
