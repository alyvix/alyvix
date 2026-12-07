// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// Added to every page and frame before the scripts of the page run. It keeps the start time
// of the action that the runtime measures, and the performance entries that the browser
// gives only to an observer. Nothing is written into the performance timeline of the page,
// so the marks and measures of the page stay its own.
(() => {
    if (window.__alyvix_timing) {
        return;
    }
    const LIMIT = 500;
    const state = { started: null, entries: [] };
    const keep = (list) => {
        for (const entry of list.getEntries()) {
            if (state.entries.length < LIMIT) {
                state.entries.push(entry.toJSON());
            }
        }
    };
    for (const type of ["paint", "largest-contentful-paint", "layout-shift", "longtask", "event"]) {
        try {
            new PerformanceObserver(keep).observe({ type, buffered: true });
        } catch (error) {
            // This browser does not know the entry type.
        }
    }
    const api = {
        start() {
            state.started = performance.now();
            return performance.timeOrigin;
        },
        // The time since start() when the document is still the same. Else the action ended
        // in a new document: its time until the event the action waited for, or until now.
        end(origin, until) {
            const now = performance.now();
            if (state.started !== null) {
                const duration = now - state.started;
                state.started = null;
                return { duration_ms: duration, navigated: false };
            }
            if (performance.timeOrigin === origin) {
                // The same document, and nothing was started here: there is no measure.
                return null;
            }
            const navigation = performance.getEntriesByType("navigation")[0];
            const reached = navigation
                ? { domcontentloaded: navigation.domContentLoadedEventEnd, load: navigation.loadEventEnd }[until]
                : 0;
            return { duration_ms: reached > 0 ? reached : now, navigated: true };
        },
        take() {
            return state.entries.splice(0);
        },
    };
    Object.defineProperty(window, "__alyvix_timing", { value: Object.freeze(api) });
})();
