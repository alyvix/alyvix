// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// Port of alyvix/core/engine/image.py of Alyvix 3 (`ImageManager.set_template` and
// `ImageManager.find`), and of the gray conversion of `EngineManager.worker`. The calls of
// OpenCV, their arguments and their order are the ones of that file: a change here changes
// what users find.

#include <cmath>
#include <limits>
#include <vector>

#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>

#include "alyvix_kernels.h"
#include "area.h"
#include "guard.h"

namespace {

// A result is dropped when its colours are farther than this from the ones of the template.
const double MAX_COLOUR_DISTANCE = 0.2;

// Colour histogram of a picture with 8 x 8 x 8 bins, as one normalised column.
cv::Mat colour_histogram(const cv::Mat &bgr) {
    const int channels[] = {0, 1, 2};
    const int bins[] = {8, 8, 8};
    const float range[] = {0, 256};
    const float *ranges[] = {range, range, range};
    cv::Mat histogram;
    cv::calcHist(&bgr, 1, channels, cv::Mat(), histogram, 3, bins, ranges);
    cv::normalize(histogram, histogram);
    const int column[] = {8 * 8 * 8, 1};
    return histogram.reshape(1, 2, column);
}

} // namespace

int ax_to_gray(const uint8_t *bgr, int width, int height, uint8_t *gray, ax_error *error) {
    return alyvix::guarded(error, [&]() -> int {
        if (bgr == nullptr || gray == nullptr || width <= 0 || height <= 0) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT,
                                "a picture and a place for its gray form are needed");
        }
        // The matrices only point to the caller's pixels; nothing is copied.
        const cv::Mat colour(height, width, CV_8UC3, const_cast<uint8_t *>(bgr));
        cv::Mat result(height, width, CV_8UC1, gray);
        cv::cvtColor(colour, result, cv::COLOR_BGR2GRAY);
        return AX_OK;
    });
}

int ax_match_template(const ax_screen *screen, const ax_rectangle *area,
                      const ax_template *wanted, double likelihood, int match_colors,
                      double scaling_factor, ax_match *matches, size_t capacity, size_t *count,
                      double *best, ax_error *error) {
    return alyvix::guarded(error, [&]() -> int {
        if (count == nullptr || best == nullptr || (matches == nullptr && capacity > 0)) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "there is no place for the results");
        }
        *count = 0;
        *best = std::numeric_limits<double>::quiet_NaN();
        if (screen == nullptr || screen->bgr == nullptr || screen->gray == nullptr) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "the screenshot is missing");
        }
        if (wanted == nullptr || wanted->bgr == nullptr || wanted->width <= 0 ||
            wanted->height <= 0) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "the template is missing");
        }
        cv::Rect searched;
        if (!alyvix::search_area(*screen, area, searched)) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT,
                                "the search area is not inside the screenshot");
        }

        // set_template
        const cv::Mat template_bgr(wanted->height, wanted->width, CV_8UC3,
                                   const_cast<uint8_t *>(wanted->bgr));
        const cv::Mat template_histogram = colour_histogram(template_bgr);
        cv::Mat template_gray;
        cv::cvtColor(template_bgr, template_gray, cv::COLOR_BGR2GRAY);

        // find
        const cv::Mat colour_screen(screen->height, screen->width, CV_8UC3,
                                    const_cast<uint8_t *>(screen->bgr));
        const cv::Mat gray_screen(screen->height, screen->width, CV_8UC1,
                                  const_cast<uint8_t *>(screen->gray));
        // Alyvix 3 also gives up when the area is exactly as large as the template.
        if (searched.height <= wanted->height || searched.width <= wanted->width) {
            return AX_OK;
        }
        const cv::Mat source = gray_screen(searched);
        cv::Mat result;
        cv::matchTemplate(source, template_gray, result, cv::TM_CCOEFF_NORMED);

        // NumPy compares the 32 bit values of the result with the likelihood as a 32 bit
        // value too.
        const float threshold = static_cast<float>(likelihood);
        const double tolerance_width =
            wanted->width / 2.0 + alyvix::OVERLAPPING_FACTOR * scaling_factor;
        const double tolerance_height =
            wanted->height / 2.0 + alyvix::OVERLAPPING_FACTOR * scaling_factor;
        std::vector<cv::Point> analysed;
        // A value that is not finite is no score: the best one is kept in the same pass.
        float highest = -std::numeric_limits<float>::infinity();
        for (int row = 0; row < result.rows; ++row) {
            const float *values = result.ptr<float>(row);
            for (int column = 0; column < result.cols; ++column) {
                if (std::isfinite(values[column]) && values[column] > highest) {
                    highest = values[column];
                }
                if (!(values[column] >= threshold)) {
                    continue;
                }
                const int x = searched.x + column;
                const int y = searched.y + row;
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
                const cv::Mat place = colour_screen(cv::Rect(x, y, wanted->width, wanted->height));
                const double distance = cv::compareHist(colour_histogram(place), template_histogram,
                                                        cv::HISTCMP_BHATTACHARYYA);
                // A place with other colours still hides the places near it.
                analysed.emplace_back(x, y);
                if (distance > MAX_COLOUR_DISTANCE && match_colors != 0) {
                    continue;
                }
                if (*count < capacity) {
                    matches[*count] = ax_match{x, y, wanted->width, wanted->height,
                                               static_cast<double>(values[column])};
                }
                ++*count;
            }
        }
        if (std::isfinite(highest)) {
            *best = static_cast<double>(highest);
        }
        return AX_OK;
    });
}
