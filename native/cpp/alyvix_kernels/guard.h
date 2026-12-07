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

} // namespace alyvix

#endif
