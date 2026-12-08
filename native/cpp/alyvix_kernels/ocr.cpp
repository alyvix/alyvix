// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// Port of the reading of text in alyvix/core/engine/text.py of Alyvix 4 (`TextManager._find_sub`
// up to the loop on the words). The calls of OpenCV and Tesseract, their arguments and their
// order are the ones of that file and of the `tesserocr` wrapper it uses: a change here
// changes the text that users read. What Alyvix 4 does with the words (patterns, dates,
// numbers) is not here.
//
// Not ported: `TextManager._find_main`, which reads text inside the text boxes of the
// contouring. Alyvix 4 never reaches it, because a text is never a main component.

#include <climits>
#include <cstddef>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include <leptonica/allheaders.h>
#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>
#include <tesseract/baseapi.h>
#include <tesseract/resultiterator.h>

#include "alyvix_kernels.h"
#include "area.h"
#include "guard.h"

struct ax_ocr {
    tesseract::TessBaseAPI api;
    // The words of the last reading, and their texts one after the other.
    std::vector<ax_word> words;
    std::string text;
};

namespace {

// `_scale_for_tesseract`: Alyvix 4 reads a picture made two times larger.
constexpr int SCALE_FOR_TESSERACT = 2;

// The wrapper of Alyvix 4 gives the picture to Tesseract as a BMP file made by Pillow, which
// says 96 dots per inch. Without a resolution Tesseract guesses one, and reads other words.
constexpr int SOURCE_RESOLUTION = 96;

// Makes the two libraries silent, once for the process: their messages would go to the
// standard error, which belongs to the host of the engine. Both settings are global in the
// libraries, so they are not written again while an engine of another thread works.
void drop_messages() {
    static std::once_flag done;
    std::call_once(done, [] {
        setMsgSeverity(L_SEVERITY_NONE);
        // Tesseract itself turns this name into the null device of Windows.
        tesseract::TessBaseAPI().SetVariable("debug_file", "/dev/null");
    });
}

// The file reader of an engine: it never reads a file, so only the bytes of the caller are
// language data.
bool no_file(const char *, std::vector<char> *) { return false; }

} // namespace

int ax_ocr_open(const uint8_t *language_data, size_t size, const char *language, ax_ocr **ocr,
                ax_error *error) {
    return alyvix::guarded(error, [&]() -> int {
        if (ocr == nullptr) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "there is no place for the engine");
        }
        *ocr = nullptr;
        if (language_data == nullptr || size == 0 || size > INT_MAX) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT,
                                "the language data is missing or too large");
        }
        if (language == nullptr || language[0] == '\0') {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "the language is missing");
        }
        drop_messages();
        auto opened = std::make_unique<ax_ocr>();
        // The wrapper of Alyvix 4 opens Tesseract with the default engine mode and nothing
        // else. Tesseract copies the data. With data it cannot use it would look for a
        // language file in the working folder: the reader refuses every file.
        if (opened->api.Init(reinterpret_cast<const char *>(language_data),
                             static_cast<int>(size), language, tesseract::OEM_DEFAULT, nullptr,
                             0, nullptr, nullptr, false, no_file) != 0) {
            return alyvix::fail(error, AX_LIBRARY_ERROR,
                                "Tesseract could not start with this language data");
        }
        // The caller owns the engine from here and gives it back with `ax_ocr_close`.
        *ocr = opened.release();
        return AX_OK;
    });
}

void ax_ocr_close(ax_ocr *ocr) {
    // The engine was made by `ax_ocr_open` with `new`. Nothing can be reported from here.
    alyvix::guarded(nullptr, [&]() -> int {
        delete ocr;
        return AX_OK;
    });
}

int ax_ocr_words(ax_ocr *ocr, const ax_screen *screen, const ax_rectangle *area,
                 size_t *word_count, size_t *text_size, ax_error *error) {
    return alyvix::guarded(error, [&]() -> int {
        if (word_count == nullptr || text_size == nullptr) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "there is no place for the sizes");
        }
        *word_count = 0;
        *text_size = 0;
        if (ocr == nullptr) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "the engine is missing");
        }
        ocr->words.clear();
        ocr->text.clear();
        if (screen == nullptr || screen->bgr == nullptr) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "the screenshot is missing");
        }
        cv::Rect read;
        if (!alyvix::search_area(*screen, area, read)) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT,
                                "the search area is not inside the screenshot");
        }
        // Alyvix 4 cannot resize a picture without pixels and then has no word.
        if (read.empty()) {
            return AX_OK;
        }

        // The matrix only points to the caller's pixels.
        const cv::Mat bgr_screen(screen->height, screen->width, CV_8UC3,
                                 const_cast<uint8_t *>(screen->bgr));
        cv::Mat bigger_image;
        cv::resize(bgr_screen(read), bigger_image,
                   cv::Size(read.width * SCALE_FOR_TESSERACT, read.height * SCALE_FOR_TESSERACT),
                   0, 0, cv::INTER_CUBIC);
        cv::Mat rgb;
        cv::cvtColor(bigger_image, rgb, cv::COLOR_BGR2RGB);

        tesseract::TessBaseAPI &api = ocr->api;
        // An engine that already read a picture must read this one as a new engine would:
        // the old classifier of Tesseract learns from the pages it reads.
        api.ClearAdaptiveClassifier();
        // Tesseract copies the picture.
        api.SetImage(rgb.data, rgb.cols, rgb.rows, 3, static_cast<int>(rgb.step));
        api.SetSourceResolution(SOURCE_RESOLUTION);
        api.SetPageSegMode(tesseract::PSM_AUTO);
        if (api.Recognize(nullptr) != 0) {
            api.Clear();
            return alyvix::fail(error, AX_LIBRARY_ERROR, "Tesseract could not read the picture");
        }

        const tesseract::PageIteratorLevel level = tesseract::RIL_WORD;
        const std::unique_ptr<tesseract::ResultIterator> words(api.GetIterator());
        if (words) {
            do {
                // Tesseract gives a new text that must be freed with `delete[]`.
                const std::unique_ptr<char[]> symbol(words->GetUTF8Text(level));
                // The wrapper raises an error for a word without text, and Alyvix 4 goes on.
                if (!symbol) {
                    continue;
                }
                ax_word word{};
                word.confidence = words->Confidence(level);
                int left = 0;
                int top = 0;
                int right = 0;
                int bottom = 0;
                words->BoundingBoxInternal(level, &left, &top, &right, &bottom);
                // `int(value / self._scale_for_tesseract)`, for values that are not negative.
                word.left = left / SCALE_FOR_TESSERACT;
                word.top = top / SCALE_FOR_TESSERACT;
                word.right = right / SCALE_FOR_TESSERACT;
                word.bottom = bottom / SCALE_FOR_TESSERACT;
                const std::string text(symbol.get());
                word.text_offset = ocr->text.size();
                word.text_size = text.size();
                ocr->text += text;
                ocr->words.push_back(word);
            } while (words->Next(level));
        }
        // Frees the picture and the results inside Tesseract; the words are copied already.
        api.Clear();

        *word_count = ocr->words.size();
        *text_size = ocr->text.size();
        return AX_OK;
    });
}

int ax_ocr_copy_words(const ax_ocr *ocr, ax_word *words, size_t word_capacity, char *text,
                      size_t text_capacity, ax_error *error) {
    return alyvix::guarded(error, [&]() -> int {
        if (ocr == nullptr) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT, "the engine is missing");
        }
        const std::size_t word_count = ocr->words.size();
        const std::size_t text_size = ocr->text.size();
        if (word_capacity < word_count || text_capacity < text_size ||
            (words == nullptr && word_count > 0) || (text == nullptr && text_size > 0)) {
            return alyvix::fail(error, AX_INVALID_ARGUMENT,
                                "there is not enough room for the words");
        }
        for (std::size_t place = 0; place < word_count; ++place) {
            words[place] = ocr->words[place];
        }
        if (text_size > 0) {
            ocr->text.copy(text, text_size);
        }
        return AX_OK;
    });
}
