# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Writes the test case file of the installation test: `testcase.json` of this folder, with
`logo.png` as the template of its vision node.

`run.py` starts it with the Python of the new environment, so the file is written by the
package of the wheel.

    python make_case.py OUTPUT.alyvix
"""

import json
import sys
from pathlib import Path

from alyvix import testcase

HERE = Path(__file__).resolve().parent


def main() -> None:
    case = testcase.new(json.loads((HERE / "testcase.json").read_text(encoding="utf-8")))
    case.archive.insert(testcase.TEMPLATE_FOLDER + "logo.png", (HERE / "logo.png").read_bytes())
    testcase.save(case, Path(sys.argv[1]))


if __name__ == "__main__":
    main()
