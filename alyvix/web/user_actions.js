// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// The page side of a recording that is Alyvix's own. The recorder of the browser library
// tells which action the user did; this script tells, for the same DOM event, where the
// element was and whether it hides its text, and it shows the bar with the one button that
// begins a recording that waits for the user, and ends a recording.
//
// Every listener is on the window in the capture phase, so it runs before the listeners of
// the library, which are on the document: the message of an event leaves the page before the
// action that the library makes of it.
(() => {
  if (window.__alyvix_user_actions) {
    return;
  }
  window.__alyvix_user_actions = true;

  const tell = (message) => {
    const send = window.__alyvix_recorder;
    if (typeof send !== 'function') {
      return Promise.resolve(undefined);
    }
    return Promise.resolve(send(message)).catch(() => undefined);
  };

  // Ids of the targets of this document; another document has another prefix.
  const prefix = Math.random().toString(36).slice(2);
  let targets = 0;
  let last = { id: null, element: null };

  const targetOf = (event) => {
    const element = event.composedPath()[0];
    return element instanceof Element ? element : null;
  };

  // A new target: the element that the next actions are about. The runtime takes the picture
  // of the page when it gets the message, so the message goes out before the page reacts.
  const aim = (element) => {
    targets += 1;
    last = { id: `${prefix}:${targets}`, element };
    const box = element.getBoundingClientRect();
    tell({ kind: 'target', id: last.id, rect: [box.x, box.y, box.width, box.height] });
  };

  const bar = { host: null, button: null };
  const inBar = (event) => bar.host !== null && event.composedPath().includes(bar.host);

  const onAim = (event) => {
    const element = targetOf(event);
    if (!event.isTrusted || element === null || inBar(event)) {
      return;
    }
    // A click into a field gives the focus too: one picture is enough.
    if (event.type === 'pointerdown' || element !== last.element) {
      aim(element);
    }
  };

  const onAction = (event) => {
    const element = targetOf(event);
    if (!event.isTrusted || element === null) {
      return;
    }
    if (inBar(event)) {
      // The bar is not a part of the page: neither the page nor the recorder see its events.
      event.stopImmediatePropagation();
      if (event.type === 'click' && event.composedPath().includes(bar.button)) {
        tell({ kind: 'button' });
      }
      return;
    }
    if (element !== last.element) {
      aim(element);
    }
    tell({
      kind: 'event',
      event: event.type,
      target: last.id,
      detail: event.detail || 0,
      key: typeof event.key === 'string' ? event.key : '',
      hidden: element instanceof HTMLInputElement && element.type === 'password',
    });
  };

  for (const type of ['pointerdown', 'focusin']) {
    window.addEventListener(type, onAim, true);
  }
  for (const type of ['click', 'auxclick', 'contextmenu', 'input', 'keydown']) {
    window.addEventListener(type, onAction, true);
  }
  // What else the library listens to: the bar keeps these to itself as well.
  for (const type of ['dblclick', 'pointerup', 'mousedown', 'mouseup', 'keyup']) {
    window.addEventListener(
      type,
      (event) => {
        if (inBar(event)) {
          event.stopImmediatePropagation();
        }
      },
      true,
    );
  }

  if (window.top !== window) {
    return;
  }

  // The bar: only in the page itself, not in its frames, and only while a recording goes on.
  const show = (label) => {
    if (bar.host !== null) {
      bar.host.remove();
      bar.host = null;
      bar.button = null;
    }
    if (typeof label !== 'string' || document.documentElement === null) {
      return;
    }
    const host = document.createElement('x-alyvix-recorder');
    host.style.cssText =
      'all: initial; position: fixed; top: 8px; right: 8px; z-index: 2147483647;';
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.style.cssText =
      'all: initial; cursor: pointer; padding: 6px 12px; border-radius: 4px;' +
      'font: 13px/1.4 system-ui, sans-serif; color: #ffffff; background: #1f2a44;' +
      'box-shadow: 0 1px 4px rgba(0, 0, 0, 0.4);';
    host.attachShadow({ mode: 'open' }).appendChild(button);
    document.documentElement.appendChild(host);
    bar.host = host;
    bar.button = button;
  };
  window.__alyvix_recorder_bar = show;

  const greet = () => tell({ kind: 'hello' }).then(show);
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', greet, { once: true });
  } else {
    greet();
  }
})();
