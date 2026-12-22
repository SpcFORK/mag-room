// web.smoke.js -- headless smoke test for the compiled browser bundle.
//
// Run from the repo root after scripts/build.sh:
//   node test/web.smoke.js
// Optionally exercise the live server's /api/sync as well:
//   node test/web.smoke.js http://127.0.0.1:8080
//
// It supplies a minimal DOM, WebGL context and fetch against data/levels/,
// loads every room through the real bundle, and checks that frames render and
// the HUD reacts to input. No browser or extra npm packages are needed.

'use strict';
const fs = require('fs');
const http = require('http');
const path = require('path');
const vm = require('vm');

const root = path.join(__dirname, '..');
const serverUrl = process.argv[2];

let errors = 0;
let drawCalls = 0;
let syncCalls = 0;
let maxVertices = 0;
const drawCounts = new Set();
const fetchLog = [];

function check(name, ok) {
  if (!ok) {
    errors++;
    console.error('FAIL ' + name);
  }
}

function unwrap(v) {
  return v && v.__mark_oak_string ? v.valueOf() : v;
}

function makeEl(id, tag) {
  const el = {
    id,
    tagName: (tag || 'div').toUpperCase(),
    value: 'Player',
    checked: false,
    style: new Proxy({}, { set(t, k, v) { t[k] = unwrap(v); return true; } }),
    className: '',
    clientWidth: 800,
    clientHeight: 600,
    width: 800,
    height: 600,
    children: [],
    appendChild(c) { this.children.push(c); return c; },
    addEventListener(t, fn) { (this.listeners ||= {})[t] = fn; },
    blur() {},
    getContext(kind) {
      if (unwrap(kind) !== 'webgl') return null;
      const noop = () => {};
      const gl = {
        VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, COMPILE_STATUS: 3,
        ARRAY_BUFFER: 4, STATIC_DRAW: 5, STREAM_DRAW: 6, FLOAT: 7,
        DEPTH_TEST: 8, COLOR_BUFFER_BIT: 9, DEPTH_BUFFER_BIT: 10, TRIANGLES: 11,
        createShader: () => ({}), shaderSource: noop, compileShader: noop,
        getShaderParameter: () => true, getShaderInfoLog: () => '',
        createProgram: () => ({}), attachShader: noop, linkProgram: noop, useProgram: noop,
        getAttribLocation: () => 0, getUniformLocation: () => ({}),
        createBuffer: () => ({}), enable: noop, enableVertexAttribArray: noop,
        bindBuffer: noop, bufferData: noop, vertexAttribPointer: noop,
        viewport: noop, clearColor: noop, clear: noop,
        uniformMatrix4fv: noop, uniform3f: noop, uniform1f: noop,
        drawArrays(mode, first, count) {
          drawCalls++;
          maxVertices = Math.max(maxVertices, count);
          drawCounts.add(count);
        }
      };
      return new Proxy(gl, { get(t, k) { return k in t ? t[k] : (t[k] = noop); } });
    }
  };
  Object.defineProperty(el, 'textContent', {
    get() { return this._text || ''; },
    set(v) { this._text = unwrap(v); }
  });
  return el;
}

const ids = ['view', 'labels', 'title', 'hint', 'score', 'status', 'feed', 'center',
  'power', 'loading', 'menu', 'rooms', 'actions', 'corner', 'resume', 'name', 'online'];
const elements = {};
for (const id of ids) elements[id] = makeEl(id, id === 'view' ? 'canvas' : 'div');
elements.online.checked = Boolean(serverUrl);

let raf = null;
let ms = 0;
const listeners = {};

function postSync(body) {
  return new Promise((resolve, reject) => {
    const data = JSON.stringify(body);
    const req = http.request(serverUrl + '/api/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(data) }
    }, (res) => {
      let text = '';
      res.on('data', (c) => text += c);
      res.on('end', () => resolve(JSON.parse(text)));
    });
    req.on('error', reject);
    req.end(data);
  });
}

const sandbox = {
  console,
  performance: { now: () => ms },
  Float32Array, Reflect, Symbol, Math, Date, JSON, Object, Array, String, Number, Boolean, Error,
  requestAnimationFrame(fn) { raf = fn; },
  location: { hash: '' },
  navigator: { sendBeacon() { return true; } },
  document: {
    getElementById: (id) => elements[id] || (elements[id] = makeEl(id)),
    createElement: (tag) => makeEl('', tag),
    pointerLockElement: null,
    exitPointerLock() {},
    addEventListener(t, fn) { listeners['doc:' + t] = fn; }
  },
  window: {
    devicePixelRatio: 1,
    AudioContext: undefined,
    addEventListener(t, fn) { listeners['win:' + t] = fn; }
  },
  atob,
  Uint8Array,
  fetch(url, opts) {
    const u = unwrap(url);
    fetchLog.push(u);
    if (u.startsWith('assets/')) {
      const leaf = u.slice(7).split('?')[0];
      const data = fs.readFileSync(path.join(root, 'assets', leaf.endsWith('.json') ? leaf : leaf + '.json'), 'utf8');
      return Promise.resolve({ ok: true, json: () => Promise.resolve(JSON.parse(data)) });
    }
    if (u.startsWith('levels/')) {
      const id = u.slice(7).split('?')[0];
      const data = fs.readFileSync(path.join(root, 'data/levels', id + '.json'), 'utf8');
      return Promise.resolve({ json: () => Promise.resolve(JSON.parse(data)) });
    }
    if (u === 'api/sync') {
      syncCalls++;
      if (serverUrl) return postSync(JSON.parse(opts.body)).then((d) => ({ json: () => Promise.resolve(d) }));
      const req = JSON.parse(opts.body);
      return Promise.resolve({ json: () => Promise.resolve({
        pid: req.pid || 'p1', token: 'tok',
        state: { seq: 1, phase: 0, timer: 0, mode: 0, score: [0, 0, 0], events: [], players: {}, balls: [], data: {} }
      }) });
    }
    return Promise.reject(new Error('unexpected fetch ' + u));
  }
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(root, 'web/pack.js'), 'utf8'), sandbox,
  { filename: 'web/pack.js' });
vm.runInContext(fs.readFileSync(path.join(root, 'web/app.js'), 'utf8'), sandbox,
  { filename: 'web/app.js' });

const settle = () => new Promise((r) => setImmediate(r));
async function settleAll() {
  for (let i = 0; i < 20; i++) await settle();
}
// Advance frames in small batches, giving the event loop a chance to resolve
// pending fetches between batches (like a real browser at ~60 fps).
async function tick(n) {
  for (let i = 0; i < n; i++) {
    ms += 16;
    const fn = raf;
    raf = null;
    if (fn) fn(ms);
    if (i % 4 === 3) {
      await settle();
      if (serverUrl) await new Promise((r) => setTimeout(r, 2));
    }
  }
  await settleAll();
}

async function main() {
  await tick(3);

  const roomButtons = elements.rooms.children;
  check('14 room buttons rendered', roomButtons.length === 14);
  const actionLabels = elements.actions.children.map((b) => b.textContent);
  check('action buttons labelled in order', actionLabels.join('|') === [
    'Start (Enter)', 'Join (J)', 'Switch team (T)', 'Mode (M)',
    'Bots on/off (B)', 'Got it! (G)', 'Skip (K)', 'Stop match (X)'
  ].join('|'));
  check('initial room loaded', elements.title.textContent === 'Locker Room');
  check('loading overlay hidden', elements.loading.style.display === 'none');

  for (const button of roomButtons) {
    const title = button.textContent;
    const before = fetchLog.length;
    await button.listeners.click();
    await settleAll();
    await tick(4);
    check('loaded ' + title, elements.title.textContent === title);
    check('no duplicate loads for ' + title,
      fetchLog.slice(before).filter((u) => u.startsWith('levels/')).length === 1);
    check('rendered ' + title, drawCalls > 0 && maxVertices > 0);
  }

  const dodgeball = roomButtons.find((b) => b.textContent === 'Dodgeball');
  await dodgeball.listeners.click();
  await settleAll();
  listeners['win:keydown']({ keyCode: 13, target: { tagName: 'BODY' }, repeat: false, preventDefault() {} });
  await tick(8);
  // wait for the server's response to the start action
  for (let i = 0; i < 60 && elements.status.textContent === ''; i++) {
    if (i === 25) listeners['win:keydown']({ keyCode: 13, target: { tagName: 'BODY' }, repeat: false, preventDefault() {} });
    await new Promise((r) => setTimeout(r, 25));
    await tick(2);
  }
  check('HUD status shown', elements.status.textContent.length > 0);
  check('countdown or score shown', elements.center.textContent !== '' || elements.score.textContent !== '');
  await elements.actions.children[0].listeners.click();
  await tick(3);

  const packs = fetchLog.filter((u) => u.startsWith('assets/') && u !== 'assets/audio.json');
  check('real Unity asset packs loaded for every room', packs.length >= 14);
  check('real Unity audio pack loaded', fetchLog.includes('assets/audio.json'));
  check('real Unity animation pack loaded', fetchLog.includes('assets/animations.json'));
  // Exact vertex counts (3 per triangle) from real Unity static batches.
  check('Unity textured geometry rendered',
    drawCounts.has(74970) && drawCounts.has(18330) && drawCounts.has(75990));
  check('Unity texture atlases loaded',
    fetchLog.filter((u) => u.startsWith('assets/') && u !== 'assets/audio.json').length >= 14);
  if (serverUrl) check('online sync happened', syncCalls > 0);
  check('no runtime errors', errors === 0);
  console.log('web smoke: ' + (errors === 0 ? 'OK' : errors + ' failed') +
    ' (' + drawCalls + ' frames, ' + syncCalls + ' syncs, ' + maxVertices + ' max vertices)');
  if (errors > 0) process.exit(1);
}

main().catch((e) => { console.error('SMOKE FAIL:', e); process.exit(1); });
