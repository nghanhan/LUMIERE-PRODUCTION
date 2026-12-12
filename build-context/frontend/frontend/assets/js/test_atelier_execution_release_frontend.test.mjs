import test from 'node:test';
import assert from 'node:assert/strict';

const imageModule = await import('./design-atelier-images.js');
const managementModule = await import('./atelier-management.js');

class FakeClassList {
  constructor(owner) { this.owner = owner; this.values = new Set(); }
  add(...values) { values.forEach(value => this.values.add(value)); }
  remove(...values) { values.forEach(value => this.values.delete(value)); }
  toggle(value, force) {
    const next = force === undefined ? !this.values.has(value) : Boolean(force);
    next ? this.values.add(value) : this.values.delete(value);
    return next;
  }
  contains(value) { return this.values.has(value); }
}

class FakeElement {
  constructor(tagName = 'div') {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.parentElement = null;
    this.dataset = {};
    this.attributes = {};
    this.style = {};
    this.classList = new FakeClassList(this);
    this.listeners = new Map();
    this.hidden = false;
    this.disabled = false;
    this.isConnected = true;
    this._text = '';
  }
  set textContent(value) { this._text = String(value ?? ''); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  set innerHTML(value) { this._text = String(value ?? ''); this.children = []; }
  get innerHTML() { return this.textContent; }
  append(...nodes) { nodes.flat().forEach(node => { if (!node) return; node.parentElement = this; this.children.push(node); }); }
  prepend(...nodes) { nodes.flat().reverse().forEach(node => { if (!node) return; node.parentElement = this; this.children.unshift(node); }); }
  before(node) { this.parentElement?.insertBefore(node, this); }
  after(node) { this.parentElement?.insertAfter(node, this); }
  replaceChildren(...nodes) { this.children = []; this._text = ''; this.append(...nodes); }
  remove() { this.parentElement?.removeChild(this); this.isConnected = false; }
  removeAttribute(name) { delete this.attributes[name]; }
  removeChild(node) { this.children = this.children.filter(child => child !== node); node.parentElement = null; }
  insertBefore(node, reference) { const index = this.children.indexOf(reference); node.parentElement = this; this.children.splice(Math.max(0, index), 0, node); }
  insertAfter(node, reference) { const index = this.children.indexOf(reference); node.parentElement = this; this.children.splice(index + 1, 0, node); }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === 'class') String(value).split(/\s+/).filter(Boolean).forEach(item => this.classList.add(item));
    if (name.startsWith('data-')) this.dataset[name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(value);
    if (name === 'id') this.id = String(value);
  }
  getAttribute(name) { return this.attributes[name] ?? null; }
  addEventListener(type, handler) { if (!this.listeners.has(type)) this.listeners.set(type, []); this.listeners.get(type).push(handler); }
  removeEventListener(type, handler) { this.listeners.set(type, (this.listeners.get(type) || []).filter(item => item !== handler)); }
  dispatchEvent(event) { for (const handler of this.listeners.get(event.type) || []) handler(event); return true; }
  querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }
  querySelectorAll(selector) { return this.children.flatMap(child => [child, ...child.querySelectorAll(selector)]).filter(child => child.matches(selector)); }
  matches(selector) {
    const id = selector.match(/^#([\w-]+)$/);
    if (id) return this.id === id[1];
    const cls = selector.match(/^\.([\w-]+)$/);
    if (cls) return this.classList.contains(cls[1]);
    const attr = selector.match(/^\[data-([\w-]+)(?:=["']?([^\]"']+)["']?)?\]$/);
    if (attr) return Object.hasOwn(this.dataset, attr[1].replace(/-([a-z])/g, (_, c) => c.toUpperCase())) &&
      (attr[2] === undefined || this.dataset[attr[1]] === attr[2]);
    return this.tagName.toLowerCase() === selector.toLowerCase();
  }
  closest(selector) { return this.matches(selector) ? this : this.parentElement?.closest(selector) ?? null; }
  cloneNode() { const node = new FakeElement(this.tagName); node.textContent = this.textContent; return node; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  focus() {}
}

class FakeDocument {
  createElement(tagName) { return new FakeElement(tagName); }
  createTextNode(value) { const node = new FakeElement('#text'); node.textContent = value; return node; }
  addEventListener() {}
  removeEventListener() {}
  get hidden() { return false; }
}

function makePanel() {
  const panel = new FakeElement('section');
  const create = new FakeElement('button'); create.setAttribute('data-exclusive-create', '');
  const image = new FakeElement('button'); image.setAttribute('data-exclusive-save', '');
  const body = new FakeElement('div'); body.setAttribute('data-exclusive-body', '');
  const status = new FakeElement('p'); status.setAttribute('data-exclusive-status', '');
  panel.append(create, image, body, status);
  return {panel, create, image, body, status};
}

function installBrowser({fetchImpl, timers = true}) {
  const previous = {
    document: globalThis.document,
    window: globalThis.window,
    MutationObserver: globalThis.MutationObserver,
    fetch: globalThis.fetch,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
  };
  const document = new FakeDocument();
  const window = {LUMIERE_API: {base: ''}, addEventListener() {}, removeEventListener() {}};
  const handles = new Map();
  let nextHandle = 1;
  globalThis.document = document;
  globalThis.window = window;
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.fetch = fetchImpl;
  if (timers) {
    globalThis.setTimeout = (callback, delay) => {
      const handle = nextHandle++;
      handles.set(handle, {callback, delay});
      if (delay === 2000) queueMicrotask(() => { if (handles.has(handle)) { handles.delete(handle); callback(); } });
      return handle;
    };
    globalThis.clearTimeout = handle => handles.delete(handle);
  }
  return () => {
    handles.clear();
    Object.assign(globalThis, previous);
  };
}

const design = {
  id: 'design-1', status: 'ready', proposal: null, pricing_snapshot: null,
  selected_generation_id: null,
};

test('executionActive keeps unreleased unknown occupied and released unknown inactive', () => {
  assert.equal(imageModule.executionActive({status: 'unknown'}), true);
  assert.equal(imageModule.executionActive({status: 'unknown', execution_released_at: null}), true);
  assert.equal(imageModule.executionActive({status: 'unknown', execution_released_at: '2026-12-12T01:00:00Z'}), false);
  assert.equal(imageModule.executionActive({status: 'reserved'}), true);
  assert.equal(imageModule.executionActive({status: 'running'}), true);
  assert.equal(imageModule.executionActive({status: 'succeeded'}), false);
  assert.equal(imageModule.executionActive({status: 'failed'}), false);
  assert.equal(imageModule.executionActive(null), false);
});

test('stageText does not present released unknown execution as success or an image', () => {
  const text = imageModule.stageText({kind: 'image', status: 'unknown', execution_released_at: 'released'});
  assert.match(text, /Ch/);
  assert.notEqual(text, imageModule.stageText({kind: 'image', status: 'succeeded'}));
});

test('mountDetail keeps released unknown runs from freezing pricing controls', () => {
  const restore = installBrowser({fetchImpl: async () => { throw new Error('unexpected fetch'); }});
  try {
    const makeData = run => ({design: {...design, proposal: {design_name: 'Synthetic design'}, can_estimate: true}, runs: [run]});
    const releasedRoot = new FakeElement('div');
    managementModule.mountDetail(releasedRoot, makeData({id: 'run-1', kind: 'content', status: 'unknown', execution_released_at: 'released'}), {compact: true});
    const activeRoot = new FakeElement('div');
    managementModule.mountDetail(activeRoot, makeData({id: 'run-2', kind: 'content', status: 'unknown'}), {compact: true});
    assert.equal(releasedRoot.querySelectorAll('button')[1].disabled, false);
    assert.equal(activeRoot.querySelectorAll('button')[1].disabled, true);
    assert.equal(releasedRoot.querySelectorAll('img').length, 0);

    const pricedRoot = new FakeElement('div');
    managementModule.mountDetail(pricedRoot, {design: {...design, proposal: {design_name: 'Synthetic design'}, can_estimate: false,
      pricing_snapshot: {status: 'estimated', total_vnd: '100'}}, runs: []}, {compact: true});
    assert.equal(pricedRoot.querySelectorAll('button')[1].disabled, true);
  } finally { restore(); }
});

test('mountImageWorkflow polls a current run state without creating a second request', {timeout: 5000}, async () => {
  const calls = [];
  const states = [
    {run: {id: 'run-1', design_id: 'design-1', kind: 'content', status: 'unknown'}},
    {run: {id: 'run-1', design_id: 'design-1', kind: 'content', status: 'succeeded'}},
  ];
  let currentRun = states[0].run;
  const restore = installBrowser({fetchImpl: async (url, options = {}) => {
    calls.push({url: String(url), method: options.method || 'GET'});
    if (String(url).endsWith('/capabilities')) return {ok: true, status: 200, json: async () => ({
      persistence_enabled: true, content_enabled: true, image_enabled: true,
      mode: 'account_daily', quota: {content: {remaining: 1}, image: {remaining: 1}},
    })};
    if (String(url).includes('/designs/design-1')) return {ok: true, status: 200, json: async () => ({design, runs: [currentRun]})};
    if (String(url).endsWith('/runs/run-1')) { currentRun = states[1].run; return {ok: true, status: 200, json: async () => states[1]}; }
    throw new Error(`unexpected fetch ${url}`);
  }});
  let panel;
  try {
    ({panel} = makePanel());
    const {status} = {status: panel.querySelector('[data-exclusive-status]')};
    const form = {
      reportValidity: () => true,
      atelierIntent: {ready: Promise.resolve(), workflow: () => ({designId: 'design-1'}), setDesign() {}, setPending() {}, setAutoImage() {}},
    };
    const formListeners = new Map();
    form.addEventListener = (type, callback) => formListeners.set(type, callback);
    form.removeEventListener = (type, callback) => { if (formListeners.get(type) === callback) formListeners.delete(type); };
    const workflow = imageModule.mountImageWorkflow(panel, {
      form, customerId: 1, render: () => '', account: async () => {},
    });
    await workflow.ready;
    assert.equal(calls.filter(call => call.method === 'POST').length, 0);
    assert.equal(calls.filter(call => call.url.endsWith('/runs/run-1')).length, 1);
    assert.notEqual(status.textContent, imageModule.stageText(states[0].run));
    assert.equal(imageModule.stageText(states[1].run), status.textContent);
    assert.equal(panel.querySelectorAll('img').length, 0);
  } finally {
    panel?.dispatchEvent({type: 'pagehide'});
    restore();
  }
});

test('reserved, running, succeeded and failed retain existing active/display semantics', () => {
  for (const status of ['reserved', 'running']) assert.equal(imageModule.executionActive({status}), true);
  for (const status of ['succeeded', 'failed']) assert.equal(imageModule.executionActive({status}), false);
  assert.notEqual(imageModule.stageText({kind: 'image', status: 'succeeded'}), imageModule.stageText({kind: 'image', status: 'failed'}));
});
