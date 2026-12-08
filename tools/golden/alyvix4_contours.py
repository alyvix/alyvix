# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Ask the contouring of Alyvix 4 which boxes it sees, and write that down.

For every screenshot of a corpus and every parameter set, the tool runs
`ContouringManager.auto_contouring` of Alyvix 4 and stores what its three readers give
(`getImageBoxes`, `getRectBoxes`, `getTextBoxes`) in `expected_contours.json`, in their order.
Nothing of the result is computed here.

The tool must run with a Python that has the dependencies of Alyvix 4 (OpenCV, NumPy). Alyvix 4
is used from its source folder, which is only read: no bytecode is written.

Usage: python -B tools/golden/alyvix4_contours.py <Alyvix 4 source folder> tools/golden/corpus
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

# The arguments of `ContouringManager` in Alyvix 4. The editor (alyvix/ide/server/views) and the
# text search (`TextManager._find_main`, alyvix/core/engine/text.py) give the same values.
PARAMETERS: dict[str, float | int] = {
    "canny_threshold1": 250 * 0.2,
    "canny_threshold2": 250 * 0.3,
    "canny_apertureSize": 3,
    "hough_threshold": 10,
    "hough_minLineLength": 30,
    "hough_maxLineGap": 1,
    "line_angle_tolerance": 0,
    "ellipse_width": 2,
    "ellipse_height": 2,
    "text_roi_emptiness": 0.45,
    "text_roi_proportion": 1.3,
    "image_roi_emptiness": 0.1,
    "vline_hw_proportion": 2,
    "vline_w_maxsize": 10,
    "hline_wh_proportion": 2,
    "hline_h_maxsize": 10,
    "rect_w_minsize": 5,
    "rect_h_minsize": 5,
    "rect_w_maxsize_01": 800,
    "rect_h_maxsize_01": 100,
    "rect_w_maxsize_02": 100,
    "rect_h_maxsize_02": 800,
    "rect_hw_proportion": 2,
    "rect_hw_w_maxsize": 10,
    "rect_wh_proportion": 2,
    "rect_wh_h_maxsize": 10,
    "hrect_proximity": 10,
    "vrect_proximity": 10,
    "vrect_others_proximity": 40,
    "hrect_others_proximity": 80,
}


def boxes(found: list[Any]) -> list[list[int]]:
    return [[int(value) for value in box] for box in found]


def run(alyvix4: Path, corpus: Path) -> None:
    sys.path.insert(0, str(alyvix4))
    import cv2
    import numpy
    from alyvix.core.contouring import ContouringManager

    resolution = json.loads((corpus / "definitions.json").read_text(encoding="utf-8"))["resolution"]
    scaling = int(resolution.partition("@")[2]) / 100

    # The editor contours a screenshot at the scaling of the screen. The second set runs it at
    # 125 %, so that the resizing of the picture is checked too.
    parameter_sets: dict[str, dict[str, Any]] = {
        "editor": {"scaling_factor": scaling, "parameters": PARAMETERS},
        "editor_at_125": {"scaling_factor": 1.25, "parameters": PARAMETERS},
    }

    results = []
    for path in sorted((corpus / "screens").glob("*.png")):
        picture = cv2.imdecode(numpy.frombuffer(path.read_bytes(), numpy.uint8), cv2.IMREAD_COLOR)
        for name, parameter_set in parameter_sets.items():
            manager = ContouringManager(**parameter_set["parameters"])
            manager.auto_contouring(picture, parameter_set["scaling_factor"])
            # The callers of Alyvix 4 call the readers without a scaling factor.
            results.append(
                {
                    "screen": path.name,
                    "parameter_set": name,
                    "image_boxes": boxes(manager.getImageBoxes()),
                    "rect_boxes": boxes(manager.getRectBoxes()),
                    "text_boxes": boxes(manager.getTextBoxes()),
                }
            )

    expected = {
        "written_by": {
            "engine": "Alyvix 4, ContouringManager.auto_contouring",
            "opencv": cv2.__version__,
            "numpy": numpy.__version__,
        },
        "parameter_sets": parameter_sets,
        "results": results,
    }
    (corpus / "expected_contours.json").write_text(
        json.dumps(expected, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    total = sum(
        len(r["image_boxes"]) + len(r["rect_boxes"]) + len(r["text_boxes"]) for r in results
    )
    print(f"{len(results)} results, {total} boxes")


if __name__ == "__main__":
    # Alyvix 4 changes the working folder when it is imported.
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
