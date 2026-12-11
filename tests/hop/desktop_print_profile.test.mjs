// Actual host entry point; only DOM, native print and the WASM boundary are synthetic.
import test from 'node:test';
import assert from 'node:assert/strict';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const {openPrintDialog} = await import(pathToFileURL(resolve(
  process.env.HOP_SOURCE ?? '.work/hop', 'apps/studio-host/src/ui/print-dialog.ts',
)));

// Same minimal fake DOM as the pinned host print-dialog.test.ts.
class FakeElement {
  id = ''; className = ''; textContent = ''; children = []; dataset = {}; connectedRoot = false;
  get isConnected() { return this.connectedRoot || Boolean(this.parent?.isConnected); }
  constructor(tag = 'div') { this.tagName = tag.toUpperCase(); }
  setAttribute() {}
  appendChild(child) { this.children.push(child); child.parent = this; return child; }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(child => child !== this); this.parent = null; }
  querySelectorAll() { return []; }
}
class FakeDocument {
  head = new FakeElement('head'); body = new FakeElement('body');
  constructor() { this.head.connectedRoot = true; this.body.connectedRoot = true; }
  createElement(tag) { return new FakeElement(tag); }
  getElementById(id) {
    const find = node => node.id === id ? node : node.children.map(find).find(Boolean);
    return find(this.head) ?? find(this.body) ?? null;
  }
  importNode(node) { return node; }
}

function harness(t, pageCount = 3, failPage = -1, {detachOnYield = false} = {}) {
  const events = [], dom = new FakeDocument(), listeners = new Map(), timers = [];
  const globals = {
    document: dom,
    DOMParser: class {
      parseFromString(svg, media) {
        assert.equal(media, 'image/svg+xml');
        assert.match(svg, /^<svg/);
        return {querySelector: () => null, documentElement: {
          tagName: 'svg', attributes: [], querySelectorAll: () => [],
        }};
      }
    },
    setTimeout(callback, delay) {
      assert.equal(delay, 0); events.push(['yield']);
      if (detachOnYield) dom.getElementById('hop-print-root')?.remove();
      callback(); return 0;
    },
    requestAnimationFrame(callback) { events.push(['frame']); callback(); return 0; },
    window: {
      print() { events.push(['native-print']); },
      addEventListener(name, listener, options) { assert.deepEqual(options, {once: true}); listeners.set(name, listener); },
      removeEventListener(name) { listeners.delete(name); },
      setTimeout(callback, delay) { timers.push({callback, delay}); return timers.length; },
      clearTimeout() {},
    },
  };
  for (const [name, value] of Object.entries(globals)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, {value, configurable: true});
    t.after(() => previous ? Object.defineProperty(globalThis, name, previous) : delete globalThis[name]);
  }
  const wasm = {
    fileName: 'synthetic.hwp', pageCount,
    getPageInfo(page) { events.push(['info', page]); return {width: 793.7, height: 1122.5}; },
    renderPageSvg() { assert.fail('Desktop printing must not use the default Screen renderer'); },
    renderPageSvgWithProfile(page, profile) {
      events.push(['render', page, profile]);
      assert.equal(profile, 'print');
      if (page === failPage) throw Error('synthetic render failure');
      return '<svg></svg>';
    },
  };
  return {wasm, dom, events, listeners, timers};
}

test('all pages use explicit Print in order before the actual native print callback', async t => {
  const h = harness(t, 6);
  await openPrintDialog(h.wasm);
  assert.deepEqual(h.events, [['info', 0], ...Array.from({length: 5}, (_, i) => ['render', i, 'print']),
    ['yield'], ['render', 5, 'print'], ['frame'], ['native-print']]);
  const root = h.dom.getElementById('hop-print-root');
  assert.equal(root.isConnected, true);
  assert.equal(root.children.length, 6);
  assert.ok(root.children.every(page => page.className === 'hop-print-page' && page.children.length === 1));
  assert.match(h.dom.getElementById('hop-print-style').textContent, /@page \{ size: 210mm 297mm; margin: 0; \}/);
  // New upstream uses a whole CSS-pixel guard below both the 1122.5px document
  // and rounded 297mm paper. This source entry check is separate from PDF pixel goldens.
  assert.match(h.dom.getElementById('hop-print-style').textContent, /height: 1121px;/);
  assert.deepEqual(h.timers.map(timer => timer.delay), [5 * 60 * 1000]);
  h.listeners.get('afterprint')();
  assert.equal(h.dom.getElementById('hop-print-root'), null);
  assert.equal(root.isConnected, false);
});

test('empty document cannot render or open native print', async t => {
  const h = harness(t, 0);
  await openPrintDialog(h.wasm);
  assert.deepEqual(h.events, []);
});

test('desktop async native print callback runs once after all Print pages without window.print', async t => {
  const h = harness(t, 2);
  let nativeCalls = 0;
  await openPrintDialog(h.wasm, {print: async () => {
    nativeCalls++;
    h.events.push(['desktop-native-print']);
    await Promise.resolve();
    h.events.push(['desktop-native-return']);
  }});
  assert.equal(nativeCalls, 1);
  assert.deepEqual(h.events, [['info', 0], ['render', 0, 'print'], ['render', 1, 'print'],
    ['frame'], ['desktop-native-print'], ['desktop-native-return']]);
});

test('a Print renderer exception cannot reach native print', async t => {
  const h = harness(t, 3, 1);
  await assert.rejects(openPrintDialog(h.wasm), /synthetic render failure/);
  assert.deepEqual(h.events, [['info', 0], ['render', 0, 'print'], ['render', 1, 'print']]);
  assert.equal(h.timers.length, 0);
});

test('an explicit native print rejection preserves the existing cleanup path', async t => {
  const h = harness(t, 1);
  await assert.rejects(openPrintDialog(h.wasm, {print() { h.events.push(['native-print']); throw Error('synthetic print failure'); }}), /synthetic print failure/);
  assert.deepEqual(h.events, [['info', 0], ['render', 0, 'print'], ['frame'], ['native-print']]);
  assert.equal(h.dom.getElementById('hop-print-root'), null);
  assert.equal(h.dom.getElementById('hop-print-style'), null);
  assert.equal(h.listeners.size, 0);
  assert.equal(h.timers.length, 0);
});


test('detaching the original print root during its yield cannot invoke native print', async t => {
  const h = harness(t, 6, -1, {detachOnYield: true});
  let calls = 0;
  await openPrintDialog(h.wasm, {print() { calls++; }});
  assert.equal(calls, 0);
  assert.deepEqual(h.events, [['info', 0], ...Array.from({length: 5}, (_, i) => ['render', i, 'print']), ['yield']]);
  assert.equal(h.dom.getElementById('hop-print-root'), null);
  assert.equal(h.listeners.size, 0);
  assert.equal(h.timers.length, 0);
});
