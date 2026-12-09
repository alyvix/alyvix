// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

// What an element of a page says about itself, for the inspector: the runtime makes the
// candidate locators from it. Called with the element and the name of the test id attribute.
(element, testIdAttribute) => {
  const MAX_TEXT = 200;
  const tidy = (value) => (typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '');
  const attribute = (name) => tidy(element.getAttribute(name));

  // The place of a node among the children of its parent that have the same tag; 0 when it
  // is the only one.
  const place = (node) => {
    const parent = node.parentElement;
    if (parent === null) {
      return 0;
    }
    const same = Array.from(parent.children).filter((child) => child.localName === node.localName);
    return same.length > 1 ? same.indexOf(node) + 1 : 0;
  };

  // A CSS path from the nearest ancestor that has an id, or from the top of the document.
  const css = [];
  // An XPath by position from the top of the document.
  const xpath = [];
  let anchored = false;
  for (let node = element; node !== null && node.nodeType === Node.ELEMENT_NODE; ) {
    const index = place(node);
    xpath.unshift(index > 0 ? `${node.localName}[${index}]` : node.localName);
    if (!anchored) {
      if (node !== element && node.id) {
        css.unshift(`#${CSS.escape(node.id)}`);
        anchored = true;
      } else {
        css.unshift(index > 0 ? `${node.localName}:nth-of-type(${index})` : node.localName);
      }
    }
    node = node.parentElement;
  }

  const attributes = {};
  for (const name of ['name', 'type', 'href', 'role', 'aria-label', 'for', 'value']) {
    const value = attribute(name);
    // The value of a field that hides its text is never read.
    const hidden =
      name === 'value' && element instanceof HTMLInputElement && element.type === 'password';
    if (value !== '' && !hidden) {
      attributes[name] = value.slice(0, MAX_TEXT);
    }
  }
  const labels = 'labels' in element && element.labels !== null ? Array.from(element.labels) : [];
  const text = tidy(element.textContent);
  const field =
    element instanceof HTMLInputElement ||
    element instanceof HTMLTextAreaElement ||
    element instanceof HTMLSelectElement;
  const box = element.getBoundingClientRect();
  return {
    tag: element.localName,
    id: element.id || '',
    classes: Array.from(element.classList),
    labels: labels.map((label) => tidy(label.textContent)).filter((label) => label !== ''),
    placeholder: attribute('placeholder'),
    title: attribute('title'),
    alt: attribute('alt'),
    test_id: attribute(testIdAttribute),
    // The text of a field is what the user typed or chose, not what the page says.
    text: field || text.length > MAX_TEXT ? '' : text,
    attributes,
    css: css.join(' > '),
    xpath: `/${xpath.join('/')}`,
    rect: [box.x, box.y, box.width, box.height],
  };
}
