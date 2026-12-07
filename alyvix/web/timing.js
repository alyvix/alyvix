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
    // The user timing marks, and the measures, that one step reads at most.
    const USER_TIMING = 50;
    const state = { started: null, entries: [] };
    const keep = (list) => {
        for (const entry of list.getEntries()) {
            if (state.entries.length < LIMIT) {
                state.entries.push(entry.toJSON());
            }
        }
    };
    const TYPES = [
        "paint",
        "largest-contentful-paint",
        "layout-shift",
        "longtask",
        "long-animation-frame",
        "event",
    ];
    for (const type of TYPES) {
        // Without a threshold the browser reports only the events of 104 ms or more.
        const threshold = type === "event" ? { durationThreshold: 16 } : {};
        try {
            new PerformanceObserver(keep).observe({ type, buffered: true, ...threshold });
        } catch (error) {
            // This browser does not know the entry type.
        }
    }
    // What a detail level reads from the page: the entries since `since`, the navigation
    // timing of a new document, and for level `full` the user timing of the page.
    const details = (since, navigated, full) => {
        const navigation = navigated ? performance.getEntriesByType("navigation")[0] : undefined;
        const found = {
            entries: state.entries.splice(0),
            navigation: navigation ? navigation.toJSON() : null,
        };
        if (full) {
            const own = (type) =>
                performance
                    .getEntriesByType(type)
                    .filter((entry) => entry.startTime >= since)
                    .slice(0, USER_TIMING)
                    .map((entry) => ({
                        name: entry.name,
                        start: entry.startTime - since,
                        duration: entry.duration,
                    }));
            found.marks = own("mark");
            found.measures = own("measure");
            found.heap = performance.memory ? performance.memory.usedJSHeapSize : null;
        }
        return found;
    };
    const api = {
        start() {
            state.started = performance.now();
            // What came before the action is not a detail of it.
            state.entries.splice(0);
            return performance.timeOrigin;
        },
        // The time since start() when the document is still the same. Else the action ended
        // in a new document: its time until the event the action waited for, or until now.
        // A detail level other than none and basic adds what the page knows about the step.
        end(origin, until, level) {
            const now = performance.now();
            const since = state.started;
            let measure;
            if (since !== null) {
                state.started = null;
                measure = { duration_ms: now - since, navigated: false };
            } else if (performance.timeOrigin === origin) {
                // The same document, and nothing was started here: there is no measure.
                return null;
            } else {
                const navigation = performance.getEntriesByType("navigation")[0];
                const reached = navigation
                    ? { domcontentloaded: navigation.domContentLoadedEventEnd, load: navigation.loadEventEnd }[until]
                    : 0;
                measure = { duration_ms: reached > 0 ? reached : now, navigated: true };
            }
            if (level === "web_vitals" || level === "network" || level === "full") {
                measure.details = details(since ?? 0, measure.navigated, level === "full");
            }
            return measure;
        },
        take() {
            return state.entries.splice(0);
        },
    };
    Object.defineProperty(window, "__alyvix_timing", { value: Object.freeze(api) });
})();
