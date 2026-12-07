// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// What every kernel uses to keep the rules of `alyvix_kernels.h`: texts cut to the size of
// their buffer, and no C++ exception across the C interface.

#ifndef ALYVIX_KERNELS_GUARD_H
#define ALYVIX_KERNELS_GUARD_H

#include <cstddef>
#include <cstdio>
#include <exception>

#include "alyvix_kernels.h"

namespace alyvix {

// Copies `text` into a buffer of `size` bytes, cut if needed and always zero-terminated.
inline void copy_text(char *buffer, std::size_t size, const char *text) noexcept {
    std::snprintf(buffer, size, "%s", text);
}

// Writes the reason of a failure, when the caller asked for it, and returns `status`.
inline int fail(ax_error *error, ax_status status, const char *reason) noexcept {
    if (error != nullptr) {
        copy_text(error->message, sizeof error->message, reason);
    }
    return status;
}

// Runs the body of a kernel. An exception becomes AX_LIBRARY_ERROR with its text; the
// exceptions of OpenCV are standard exceptions too.
template <typename Body> int guarded(ax_error *error, Body &&body) noexcept {
    try {
        return body();
    } catch (const std::exception &problem) {
        return fail(error, AX_LIBRARY_ERROR, problem.what());
    } catch (...) {
        return fail(error, AX_LIBRARY_ERROR, "an error that is not a standard exception");
    }
}

// Alyvix 4 drops a result that is close to an earlier one. `overlapping_factor` of its
// managers is 20 pixels at a scaling of 100 %.
constexpr double OVERLAPPING_FACTOR = 20.0;

// True when (x, y) is inside the tolerance around (earlier_x, earlier_y), borders included.
inline bool is_near(int x, int y, int earlier_x, int earlier_y, double tolerance_width,
                    double tolerance_height) noexcept {
    return x >= earlier_x - tolerance_width && x <= earlier_x + tolerance_width &&
           y >= earlier_y - tolerance_height && y <= earlier_y + tolerance_height;
}

} // namespace alyvix

#endif
