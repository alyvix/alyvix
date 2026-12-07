// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// The part of a screenshot that a search reads.

#ifndef ALYVIX_KERNELS_AREA_H
#define ALYVIX_KERNELS_AREA_H

#include <opencv2/core.hpp>

#include "alyvix_kernels.h"

namespace alyvix {

// Gives the rectangle to search: `area`, or the whole screenshot without one. False when the
// screenshot has no pixels or the area is not inside it.
inline bool search_area(const ax_screen &screen, const ax_rectangle *area, cv::Rect &result) {
    if (screen.width <= 0 || screen.height <= 0) {
        return false;
    }
    if (area == nullptr) {
        result = cv::Rect(0, 0, screen.width, screen.height);
        return true;
    }
    // Written without sums of the caller's numbers, which could overflow.
    if (area->x < 0 || area->y < 0 || area->width < 0 || area->height < 0 ||
        area->x > screen.width || area->width > screen.width - area->x ||
        area->y > screen.height || area->height > screen.height - area->y) {
        return false;
    }
    result = cv::Rect(area->x, area->y, area->width, area->height);
    return true;
}

} // namespace alyvix

#endif
