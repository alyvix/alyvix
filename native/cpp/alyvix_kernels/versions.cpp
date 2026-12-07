// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

#include <memory>
#include <string>

#include <leptonica/allheaders.h>
#include <opencv2/core/utility.hpp>
#include <tesseract/baseapi.h>

#include "alyvix_kernels.h"
#include "guard.h"

int ax_get_versions(ax_versions *versions, ax_error *error) {
    return alyvix::guarded(error, [&]() -> int {
        if (versions == nullptr) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "there is no place for the versions");
        }
        alyvix::copy_text(versions->opencv, sizeof versions->opencv,
                          cv::getVersionString().c_str());
        alyvix::copy_text(versions->tesseract, sizeof versions->tesseract,
                          tesseract::TessBaseAPI::Version());
        // Leptonica gives a new text that only its own function may free: "leptonica-1.87.0",
        // and with some compilers the date of its build after a space.
        const std::unique_ptr<char, void (*)(void *)> leptonica(getLeptonicaVersion(), lept_free);
        if (!leptonica) {
            return alyvix::fail(error, AX_LIBRARY_ERROR, "Leptonica did not give its version");
        }
        std::string version(leptonica.get());
        version = version.substr(0, version.find(' '));
        const std::string name = "leptonica-";
        if (version.compare(0, name.size(), name) == 0) {
            version.erase(0, name.size());
        }
        alyvix::copy_text(versions->leptonica, sizeof versions->leptonica, version.c_str());
        return AX_OK;
    });
}
