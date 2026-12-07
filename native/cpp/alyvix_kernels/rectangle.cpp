// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// Port of alyvix/core/engine/rectangle.py of Alyvix 4 (`RectangleManager.find`). The calls of
// OpenCV, their arguments and their order are the ones of that file: a change here changes
// what users find.

#include <array>
#include <cstddef>
#include <vector>

#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>

#include "alyvix_kernels.h"
#include "area.h"
#include "guard.h"

namespace {

// Median of the bytes of a picture with one channel, as NumPy gives it: with an even number
// of values, the mean of the two in the middle.
double median(const cv::Mat &channel) {
    std::array<std::size_t, 256> counts{};
    for (int row = 0; row < channel.rows; ++row) {
        const uint8_t *values = channel.ptr<uint8_t>(row);
        for (int column = 0; column < channel.cols; ++column) {
            ++counts[values[column]];
        }
    }
    const std::size_t total = channel.total();
    // Places, counted from zero, of the two middle values in the sorted list; the same place
    // twice when the number of values is odd.
    const std::size_t low_place = (total - 1) / 2;
    const std::size_t high_place = total / 2;
    int low = -1;
    std::size_t seen = 0;
    for (int value = 0; value < 256; ++value) {
        seen += counts[static_cast<std::size_t>(value)];
        if (low < 0 && seen > low_place) {
            low = value;
        }
        if (seen > high_place) {
            return (low + value) / 2.0;
        }
    }
    return 0.0; // not reached: the picture is never empty here
}

// `_median_canny`: the two thresholds follow the median of the channel.
cv::Mat median_canny(const cv::Mat &channel, double low_ratio, double high_ratio) {
    const double middle = median(channel);
    cv::Mat edges;
    cv::Canny(channel, edges, static_cast<int>(low_ratio * middle),
              static_cast<int>(high_ratio * middle));
    return edges;
}

} // namespace

int ax_find_rectangles(const ax_screen *screen, const ax_rectangle *area, int min_width,
                       int max_width, int min_height, int max_height, double scaling_factor,
                       ax_rectangle *found, size_t capacity, size_t *count, ax_error *error) {
    return alyvix::guarded(error, [&]() -> int {
        if (count == nullptr || (found == nullptr && capacity > 0)) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "there is no place for the results");
        }
        *count = 0;
        if (screen == nullptr || screen->bgr == nullptr) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "the screenshot is missing");
        }
        cv::Rect searched;
        if (!alyvix::search_area(*screen, area, searched) || searched.empty()) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT,
                                "the search area is empty or not inside the screenshot");
        }

        const cv::Mat colour_screen(screen->height, screen->width, CV_8UC3,
                                    const_cast<uint8_t *>(screen->bgr));
        const cv::Mat source = colour_screen(searched);

        // Edges of each channel, joined into one picture.
        std::vector<cv::Mat> channels;
        cv::split(source, channels);
        cv::Mat edges = median_canny(channels[0], 0.2, 0.3);
        cv::bitwise_or(edges, median_canny(channels[1], 0.2, 0.3), edges);
        cv::bitwise_or(edges, median_canny(channels[2], 0.2, 0.3), edges);

        std::vector<std::vector<cv::Point>> contours;
        cv::findContours(edges, contours, cv::RETR_TREE, cv::CHAIN_APPROX_SIMPLE);

        // In Python the two sums are divided as real numbers.
        const double tolerance_width =
            ((static_cast<double>(min_width) + max_width) / 2.0) / 2.0 +
            alyvix::OVERLAPPING_FACTOR * scaling_factor;
        const double tolerance_height =
            ((static_cast<double>(min_height) + max_height) / 2.0) / 2.0 +
            alyvix::OVERLAPPING_FACTOR * scaling_factor;
        std::vector<cv::Point> analysed;
        for (auto contour = contours.rbegin(); contour != contours.rend(); ++contour) {
            const cv::Rect box = cv::boundingRect(*contour);
            const int x = searched.x + box.x;
            const int y = searched.y + box.y;
            if (box.width < min_width || box.width > max_width || box.height < min_height ||
                box.height > max_height) {
                continue;
            }
            bool already_found = false;
            for (const cv::Point &earlier : analysed) {
                if (alyvix::is_near(x, y, earlier.x, earlier.y, tolerance_width,
                                    tolerance_height)) {
                    already_found = true;
                }
            }
            if (already_found) {
                continue;
            }
            analysed.emplace_back(x, y);
            if (*count < capacity) {
                found[*count] = ax_rectangle{x, y, box.width, box.height};
            }
            ++*count;
        }
        return AX_OK;
    });
}
