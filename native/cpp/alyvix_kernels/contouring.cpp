// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// Port of alyvix/core/contouring.py of Alyvix 4 (`ContouringManager.auto_contouring` and its
// readers `getImageBoxes`, `getRectBoxes`, `getTextBoxes`). The calls of OpenCV, their
// arguments and their order are the ones of that file: a change here changes the boxes that
// users are offered and the text that is read.
//
// Left out, because no caller of Alyvix 4 reads them: the debug pictures, the masks that
// `auto_contouring` returns, and the boxes it also paints on `edges` (that matrix is not read
// after the Hough lines). The readers multiply by a scaling factor that every caller leaves
// at 1, so they give the boxes as they are.

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <vector>

#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>

#include "alyvix_kernels.h"
#include "guard.h"

namespace {

using Contours = std::vector<std::vector<cv::Point>>;

// The boxes of `ContouringManager`, each kind in the order of Alyvix 4.
struct contour_boxes {
    std::vector<cv::Rect> image;
    std::vector<cv::Rect> rect;
    std::vector<cv::Rect> text;
};

// The bounding rectangles of the outlines, in the order of the outlines.
std::vector<cv::Rect> bounding_boxes(const Contours &contours) {
    std::vector<cv::Rect> boxes;
    boxes.reserve(contours.size());
    for (const std::vector<cv::Point> &contour : contours) {
        boxes.push_back(cv::boundingRect(contour));
    }
    return boxes;
}

// `sorted(boxes, key=lambda element: (element[1], element[0]))`: by row, then by column. The
// sort of Python keeps the order of equal keys.
void sort_by_row(std::vector<cv::Rect> &boxes) {
    std::stable_sort(boxes.begin(), boxes.end(), [](const cv::Rect &first, const cv::Rect &second) {
        return first.y != second.y ? first.y < second.y : first.x < second.x;
    });
}

// The outer outlines of a picture of edges, sorted by row.
std::vector<cv::Rect> outer_boxes_by_row(const cv::Mat &picture) {
    Contours contours;
    cv::findContours(picture, contours, cv::RETR_EXTERNAL, cv::CHAIN_APPROX_NONE);
    std::vector<cv::Rect> boxes = bounding_boxes(contours);
    sort_by_row(boxes);
    return boxes;
}

// `hist[255] > area * emptiness`: the number of white pixels in a part of a picture against
// a share of its area. NumPy compares the 32 bit value of the histogram with the Python
// number as a 32 bit value too.
bool is_full_enough(const cv::Mat &picture, const cv::Rect &box, double emptiness) {
    const cv::Mat part = picture(box);
    const int channel = 0;
    const int bins = 256;
    const float range[] = {0, 256};
    const float *ranges[] = {range};
    cv::Mat histogram;
    cv::calcHist(&part, 1, &channel, cv::Mat(), histogram, 1, &bins, ranges);
    const double area = static_cast<double>(box.width) * box.height;
    return histogram.at<float>(255) > static_cast<float>(area * emptiness);
}

// `cv2.rectangle(picture, (x, y), (x + w - 1, y + h - 1), (0, 0, 0), -1)`.
void paint_black(cv::Mat &picture, const cv::Rect &box) {
    cv::rectangle(picture, cv::Point(box.x, box.y),
                  cv::Point(box.x + box.width - 1, box.y + box.height - 1), cv::Scalar(0, 0, 0),
                  -1);
}

// Port of `ContouringManager.auto_contouring`. `bgr` is a whole picture with three channels
// (blue, green, red), not a part of a larger matrix: the filters would read the pixels around
// a part. `scaling_factor` must be larger than zero. OpenCV throws on settings it cannot use.
contour_boxes auto_contour(const cv::Mat &bgr, double scaling_factor,
                           const ax_contour_parameters &parameters) {
    const ax_contour_parameters &p = parameters;
    contour_boxes result;

    cv::Mat img;
    cv::resize(bgr, img, cv::Size(0, 0), 1 / scaling_factor, 1 / scaling_factor);

    cv::Mat edges;
    cv::Canny(img, edges, p.canny_threshold1, p.canny_threshold2, p.canny_aperture_size, true);

    // `edges_ori` of Alyvix 4 is `edges` itself here: nothing below changes `edges`.
    cv::Mat bw = edges.clone();

    std::vector<cv::Vec4i> lines;
    cv::HoughLinesP(edges.clone(), lines, 1, CV_PI / 180, p.hough_threshold,
                    p.hough_min_line_length, p.hough_max_line_gap);

    // Horizontal and vertical lines are erased.
    for (const cv::Vec4i &line : lines) {
        const int x1 = line[0];
        const int y1 = line[1];
        const int x2 = line[2];
        const int y2 = line[3];
        const double angle =
            std::atan2(static_cast<double>(y2 - y1), static_cast<double>(x2 - x1)) * 180. / CV_PI;
        if (std::abs(angle) <= 0 + p.line_angle_tolerance ||
            std::abs(angle) >= 90 - p.line_angle_tolerance) {
            cv::line(bw, cv::Point(x1, y1), cv::Point(x2, y2), cv::Scalar(0, 0, 0), 3);
        }
    }

    const cv::Mat kernel = cv::getStructuringElement(
        cv::MORPH_ELLIPSE, cv::Size(p.ellipse_width, p.ellipse_height));
    cv::Mat gradient;
    cv::morphologyEx(bw, gradient, cv::MORPH_GRADIENT, kernel);
    bw = gradient;

    cv::Mat bw_copy = bw.clone();

    // Text: full enough, and wider than high.
    for (const cv::Rect &box : outer_boxes_by_row(bw)) {
        if (is_full_enough(bw, box, p.text_roi_emptiness) && (box.width > 4 && box.height > 4)) {
            if (box.width > box.height * p.text_roi_proportion) {
                paint_black(bw_copy, box);
                result.text.push_back(box);
            }
        }
    }

    // Pictures: what is left, without thin lines. A picture found hides itself from the
    // pictures after it, because `bw_copy` is read while it is painted.
    for (const cv::Rect &box : outer_boxes_by_row(bw_copy)) {
        const int w = box.width;
        const int h = box.height;
        if (is_full_enough(bw_copy, box, p.image_roi_emptiness) && (w > 4 && h > 4)) {
            if ((h > w * p.vline_hw_proportion) && (w <= p.vline_w_maxsize)) {
                continue;
            }
            if ((w > h * p.hline_wh_proportion) && (h <= p.hline_h_maxsize)) {
                continue;
            }
            paint_black(bw_copy, box);
            result.image.push_back(box);
        }
    }

    // Rectangles: every outline of the first edges, in the order OpenCV lists them.
    Contours contours;
    cv::findContours(edges, contours, cv::RETR_LIST, cv::CHAIN_APPROX_NONE);

    std::vector<cv::Rect> other_objects_found = result.image;
    other_objects_found.insert(other_objects_found.end(), result.text.begin(), result.text.end());
    std::vector<cv::Point> analyzed_points;

    for (const cv::Rect &box : bounding_boxes(contours)) {
        const int x = box.x;
        const int y = box.y;
        const int w = box.width;
        const int h = box.height;

        if (w < p.rect_w_minsize || h < p.rect_h_minsize) {
            continue;
        }
        if (w >= p.rect_w_maxsize_01 && h >= p.rect_h_maxsize_01) {
            continue;
        }
        if (w >= p.rect_w_maxsize_02 && h >= p.rect_h_maxsize_02) {
            continue;
        }
        if ((h > w * p.rect_hw_proportion) && (w <= p.rect_hw_w_maxsize)) {
            continue;
        }
        if ((w > h * p.rect_wh_proportion) && (h <= p.rect_wh_h_maxsize)) {
            continue;
        }

        const bool is_already_found =
            std::any_of(analyzed_points.begin(), analyzed_points.end(),
                        [&](const cv::Point &point) {
                            return alyvix::is_near(x, y, point.x, point.y, p.hrect_proximity,
                                           p.vrect_proximity);
                        });
        if (is_already_found) {
            continue;
        }
        const bool is_already_found_on_other =
            std::any_of(other_objects_found.begin(), other_objects_found.end(),
                        [&](const cv::Rect &other) {
                            return x >= other.x && y >= other.y && w <= other.width &&
                                   h <= other.height &&
                                   other.height < p.vrect_others_proximity &&
                                   other.width < p.hrect_others_proximity;
                        });
        if (!is_already_found_on_other) {
            analyzed_points.emplace_back(x, y);
            result.rect.push_back(box);
        }
    }
    return result;
}

// Writes the boxes that fit into a list of the caller and the number found.
void give(const std::vector<cv::Rect> &boxes, ax_rectangle_list &list) {
    list.count = boxes.size();
    const std::size_t written = std::min(list.capacity, boxes.size());
    for (std::size_t place = 0; place < written; ++place) {
        const cv::Rect &box = boxes[place];
        list.boxes[place] = ax_rectangle{box.x, box.y, box.width, box.height};
    }
}

bool is_usable(const ax_rectangle_list *list) {
    return list != nullptr && (list->boxes != nullptr || list->capacity == 0);
}

} // namespace

int ax_auto_contour(const ax_screen *screen, double scaling_factor,
                    const ax_contour_parameters *parameters, ax_rectangle_list *image_boxes,
                    ax_rectangle_list *rect_boxes, ax_rectangle_list *text_boxes,
                    ax_error *error) {
    return alyvix::guarded(error, [&]() -> int {
        if (!is_usable(image_boxes) || !is_usable(rect_boxes) || !is_usable(text_boxes)) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "there is no place for the boxes");
        }
        image_boxes->count = 0;
        rect_boxes->count = 0;
        text_boxes->count = 0;
        if (screen == nullptr || screen->bgr == nullptr || screen->width <= 0 ||
            screen->height <= 0) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "the screenshot is missing");
        }
        if (parameters == nullptr) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "the contour settings are missing");
        }
        if (!std::isfinite(scaling_factor) || scaling_factor <= 0) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT,
                                "the scaling factor must be a number larger than zero");
        }

        // The matrix only points to the caller's pixels, and it is the whole picture.
        const cv::Mat bgr(screen->height, screen->width, CV_8UC3,
                          const_cast<uint8_t *>(screen->bgr));
        const contour_boxes boxes = auto_contour(bgr, scaling_factor, *parameters);
        give(boxes.image, *image_boxes);
        give(boxes.rect, *rect_boxes);
        give(boxes.text, *text_boxes);
        return AX_OK;
    });
}
