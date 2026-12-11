// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// The page side of a recording that is Alyvix's own. The recorder of the browser library
// marks the element under the mouse, shows its locator and tells which action the user did;
// this script tells, for the same DOM event, where the element was and whether it hides its
// text, and it shows the bar of the recording: the button that begins a recording that waits
// for the user and ends a recording, and the assertion tools of the library.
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

  const bar = { host: null, button: null, grip: null, dot: null, tools: [], mode: 'none' };
  // Where the user moved the bar along the top of the page, and the move that goes on.
  bar.offset = 0;
  bar.drag = undefined;
  const inBar = (event) => bar.host !== null && event.composedPath().includes(bar.host);
  // What the library draws over the page (its marks, its menu of actions, the dialogs of its
  // assertions) is not a part of the page either: the library handles those events alone.
  const inLibrary = (event) =>
    event.composedPath().some((node) => node instanceof Element && node.localName === 'x-pw-glass');

  const onAim = (event) => {
    const element = targetOf(event);
    if (!event.isTrusted || element === null || inBar(event) || inLibrary(event)) {
      return;
    }
    // A click into a field gives the focus too: one picture is enough.
    if (event.type === 'pointerdown' || element !== last.element) {
      aim(element);
    }
  };

  const onAction = (event) => {
    const element = targetOf(event);
    if (!event.isTrusted || element === null || inBar(event) || inLibrary(event)) {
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

  // The bar ---------------------------------------------------------------------------------

  // The modes of the recorder of the library in which it tells what the user does.
  const ASSERTING = ['assertingVisibility', 'assertingText', 'assertingValue', 'assertingSnapshot'];
  const TOLD = ['recording', ...ASSERTING];
  // The assertion tools of the library: its mode, its title and its icon. The icons are
  // Codicons (https://github.com/microsoft/vscode-codicons, CC BY 4.0), the ones that the
  // toolbar of the library shows for these tools.
  const TOOLS = [
    [
      'assertingVisibility',
      'Assert visibility',
      [
        'M7.99993 6.00316C9.47266 6.00316 10.6666 7.19708 10.6666 8.66981C10.6666 10.1426 9.47266 11.3365 7.99993 11.3365C6.52715 11.3365 5.33324 10.1426 5.33324 8.66981C5.33324 7.19708 6.52715 6.00316 7.99993 6.00316ZM7.99993 7.00315C7.07946 7.00315 6.33324 7.74935 6.33324 8.66981C6.33324 9.59028 7.07946 10.3365 7.99993 10.3365C8.9204 10.3365 9.6666 9.59028 9.6666 8.66981C9.6666 7.74935 8.9204 7.00315 7.99993 7.00315ZM7.99993 3.66675C11.0756 3.66675 13.7307 5.76675 14.4673 8.70968C14.5344 8.97755 14.3716 9.24908 14.1037 9.31615C13.8358 9.38315 13.5643 9.22041 13.4973 8.95248C12.8713 6.45205 10.6141 4.66675 7.99993 4.66675C5.38454 4.66675 3.12664 6.45359 2.50182 8.95555C2.43491 9.22341 2.16348 9.38635 1.89557 9.31948C1.62766 9.25255 1.46471 8.98115 1.53162 8.71321C2.26701 5.76856 4.9229 3.66675 7.99993 3.66675Z',
      ],
    ],
    [
      'assertingText',
      'Assert text',
      [
        'M0 11H1V13H15V11H16V14H15H1H0V11Z',
        'M6.84048 11H5.95963V10.1406H5.93814C5.555 10.7995 4.99104 11.1289 4.24625 11.1289C3.69839 11.1289 3.26871 10.9839 2.95718 10.6938C2.64924 10.4038 2.49527 10.0189 2.49527 9.53906C2.49527 8.51139 3.10041 7.91341 4.3107 7.74512L5.95963 7.51416C5.95963 6.57959 5.58186 6.1123 4.82632 6.1123C4.16389 6.1123 3.56591 6.33789 3.03238 6.78906V5.88672C3.57307 5.54297 4.19612 5.37109 4.90152 5.37109C6.19416 5.37109 6.84048 6.05501 6.84048 7.42285V11ZM5.95963 8.21777L4.63297 8.40039C4.22476 8.45768 3.91682 8.55973 3.70914 8.70654C3.50145 8.84977 3.39761 9.10579 3.39761 9.47461C3.39761 9.74316 3.4925 9.96338 3.68228 10.1353C3.87564 10.3035 4.13166 10.3877 4.45035 10.3877C4.8872 10.3877 5.24706 10.2355 5.52994 9.93115C5.8164 9.62321 5.95963 9.2347 5.95963 8.76562V8.21777Z',
        'M9.3475 10.2051H9.32601V11H8.44515V2.85742H9.32601V6.4668H9.3475C9.78076 5.73633 10.4146 5.37109 11.2489 5.37109C11.9543 5.37109 12.5057 5.61816 12.9032 6.1123C13.3042 6.60286 13.5047 7.26172 13.5047 8.08887C13.5047 9.00911 13.2809 9.74674 12.8333 10.3018C12.3857 10.8532 11.7734 11.1289 10.9964 11.1289C10.2695 11.1289 9.71989 10.821 9.3475 10.2051ZM9.32601 7.98682V8.75488C9.32601 9.20964 9.47282 9.59635 9.76644 9.91504C10.0636 10.2301 10.4396 10.3877 10.8944 10.3877C11.4279 10.3877 11.8451 10.1836 12.1458 9.77539C12.4502 9.36719 12.6024 8.79964 12.6024 8.07275C12.6024 7.46045 12.4609 6.98063 12.1781 6.6333C11.8952 6.28597 11.512 6.1123 11.0286 6.1123C10.5166 6.1123 10.1048 6.29134 9.7933 6.64941C9.48177 7.00391 9.32601 7.44971 9.32601 7.98682Z',
      ],
    ],
    [
      'assertingValue',
      'Assert value',
      ['M4 6h8v1H4V6zm8 3H4v1h8V9z', 'M1 4l1-1h12l1 1v8l-1 1H2l-1-1V4zm1 0v8h12V4H2z'],
    ],
    [
      'assertingSnapshot',
      'Assert snapshot',
      [
        'M10.57 1.14l3.28 3.3.15.36v9.7l-.5.5h-11l-.5-.5v-13l.5-.5h7.72l.35.14zM10 5h3l-3-3v3zM3 2v12h10V6H9.5L9 5.5V2H3zm2.062 7.533l1.817-1.828L6.17 7 4 9.179v.707l2.171 2.174.707-.707-1.816-1.82zM8.8 7.714l.7-.709 2.189 2.175v.709L9.5 12.062l-.705-.709 1.831-1.82L8.8 7.714z',
      ],
    ],
  ];
  // The look of the toolbar of the library: a light strip at the top of the page.
  const STYLE = `
    :host { all: initial; position: fixed; top: 0; left: 50%; z-index: 2147483647; }
    .bar { display: flex; align-items: center; gap: 2px; padding: 2px 4px; border-radius: 3px;
      font: 13px/1.4 system-ui, sans-serif; color: #333; background: #fffd;
      box-shadow: #0000001a 0 5px 5px, #00000033 0 0 2px; user-select: none; }
    .grip { width: 12px; height: 24px; cursor: grab; border-left: 2px dotted #888;
      border-right: 2px dotted #888; box-sizing: border-box; margin: 0 4px 0 2px; }
    .dot { width: 10px; height: 10px; margin: 0 6px 0 2px; border-radius: 50%;
      background: #9a9a9a; }
    .dot.on { background: #a1260d; }
    button { all: unset; cursor: pointer; border-radius: 3px; }
    .tool { width: 28px; height: 28px; display: flex; align-items: center;
      justify-content: center; }
    .tool svg { width: 16px; height: 16px; fill: #3a3a3a; }
    .tool:hover { background: #dbdbdb; }
    .tool.toggled { background: #8acae480; }
    .tool.disabled { cursor: default; background: none; }
    .tool.disabled svg { fill: #61616180; }
    .main { margin-left: 6px; padding: 4px 12px; color: #fff; background: #1f2a44;
      white-space: nowrap; }
  `;

  // The mode of the recorder of the library, and where the user moved the bar: the library
  // keeps both for all the pages of the browser.
  const refresh = async () => {
    const read = window.__pw_recorderState;
    const state =
      typeof read === 'function' ? await Promise.resolve(read()).catch(() => null) : null;
    if (bar.host === null || bar.drag !== undefined) {
      return;
    }
    bar.mode = state !== null && typeof state.mode === 'string' ? state.mode : 'none';
    bar.dot.classList.toggle('on', TOLD.includes(bar.mode));
    for (const tool of bar.tools) {
      tool.classList.toggle('toggled', tool.dataset.mode === bar.mode);
      tool.classList.toggle('disabled', !TOLD.includes(bar.mode));
    }
    const offset = state !== null && typeof state.overlay === 'object' ? state.overlay.offsetX : 0;
    move(typeof offset === 'number' ? offset : 0);
  };

  const move = (offset) => {
    bar.offset = offset;
    bar.host.style.transform = `translateX(calc(-50% + ${offset}px))`;
  };

  const setMode = (mode) => {
    const set = window.__pw_recorderSetMode;
    if (typeof set === 'function') {
      Promise.resolve(set(mode)).catch(() => undefined).then(refresh);
    }
  };

  // The bar is not a part of the page: neither the page nor the library see its events.
  const onBar = (event) => {
    if (bar.drag !== undefined && (event.type === 'mousemove' || event.type === 'mouseup')) {
      event.stopImmediatePropagation();
      move(bar.drag.offset + event.clientX - bar.drag.x);
      if (event.type === 'mouseup' || event.buttons === 0) {
        bar.drag = undefined;
        const keep = window.__pw_recorderSetOverlayState;
        if (typeof keep === 'function') {
          Promise.resolve(keep({ offsetX: bar.offset })).catch(() => undefined);
        }
      }
      return;
    }
    if (!inBar(event)) {
      return;
    }
    event.stopImmediatePropagation();
    if (!event.isTrusted) {
      return;
    }
    const path = event.composedPath();
    if (event.type === 'mousedown') {
      // The page keeps its focus, and the grip moves the bar along the top of the page.
      event.preventDefault();
      if (path.includes(bar.grip)) {
        bar.drag = { x: event.clientX, offset: bar.offset };
      }
    } else if (event.type === 'click') {
      const tool = bar.tools.find((item) => path.includes(item));
      if (path.includes(bar.button)) {
        tell({ kind: 'button' });
      } else if (tool !== undefined && !tool.classList.contains('disabled')) {
        // As the toolbar of the library: a tool that is on goes off.
        setMode(tool.dataset.mode === bar.mode ? 'recording' : tool.dataset.mode);
      }
    }
  };
  // What the library and this script listen to.
  for (const type of [
    'click',
    'auxclick',
    'dblclick',
    'contextmenu',
    'pointerdown',
    'pointerup',
    'mousedown',
    'mouseup',
    'mousemove',
    'mouseenter',
    'mouseleave',
    'focus',
    'keydown',
    'keyup',
  ]) {
    window.addEventListener(type, onBar, true);
  }

  if (window.top !== window) {
    return;
  }

  const svg = (paths) => {
    const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    icon.setAttribute('viewBox', '0 0 16 16');
    for (const d of paths) {
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('fill-rule', 'evenodd');
      path.setAttribute('d', d);
      icon.appendChild(path);
    }
    return icon;
  };

  // The bar: only in the page itself, not in its frames, and only while a recording goes on.
  const show = (label) => {
    if (bar.host !== null) {
      clearInterval(bar.timer);
      bar.host.remove();
      bar.host = null;
      bar.drag = undefined;
    }
    if (typeof label !== 'string' || document.documentElement === null) {
      return;
    }
    const host = document.createElement('x-alyvix-recorder');
    const root = host.attachShadow({ mode: 'open' });
    // A style sheet made here is allowed by a page that forbids inline styles.
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(STYLE);
    root.adoptedStyleSheets = [sheet];
    const strip = document.createElement('div');
    strip.className = 'bar';
    bar.grip = document.createElement('div');
    bar.grip.className = 'grip';
    bar.grip.title = 'Move';
    bar.dot = document.createElement('div');
    bar.dot.className = 'dot';
    bar.tools = TOOLS.map(([mode, title, paths]) => {
      const tool = document.createElement('button');
      tool.type = 'button';
      tool.className = 'tool disabled';
      tool.title = title;
      tool.setAttribute('aria-label', title);
      tool.dataset.mode = mode;
      tool.appendChild(svg(paths));
      return tool;
    });
    bar.button = document.createElement('button');
    bar.button.type = 'button';
    bar.button.className = 'main';
    bar.button.textContent = label;
    strip.append(bar.grip, bar.dot, ...bar.tools, bar.button);
    root.appendChild(strip);
    document.documentElement.appendChild(host);
    bar.host = host;
    move(bar.offset);
    refresh();
    // The library changes its mode by itself too, when an assertion is made.
    bar.timer = setInterval(refresh, 500);
  };
  window.__alyvix_recorder_bar = show;

  // What the runtime answers to a new document: the label of the bar, or nothing when no
  // recording goes on.
  const greet = () => tell({ kind: 'hello' }).then(show);
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', greet, { once: true });
  } else {
    greet();
  }
})();
