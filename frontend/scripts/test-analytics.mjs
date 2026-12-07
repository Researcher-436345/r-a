import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import { setImmediate } from 'node:timers/promises';
import ts from 'typescript';

const source = await readFile(new URL('../src/shared/lib/analytics.ts', import.meta.url), 'utf8');
let moduleNumber = 0;
const uuid = () => webcrypto.randomUUID();
const storage = () => {
  const values = new Map();
  return { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value) };
};

async function setup(savedStorage = storage(), env = {}) {
  const state = {
    token: null, now: Date.now(), env: { DEV: false, ...env }, requests: [], timers: [],
    localStorage: savedStorage, sessionStorage: storage(), location: { pathname: '/' },
    document: { visibilityState: 'visible', documentElement: { lang: 'ru' }, addEventListener() {} },
    window: { addEventListener() {} }, matchMedia: () => ({ matches: false }),
    crypto: webcrypto,
    setTimeout: fn => { state.timers.push(fn); return state.timers.length; },
    fetch: async (url, options) => { state.requests.push({ url, ...options, body: JSON.parse(options.body) }); return { status: 204 }; },
  };
  globalThis.analyticsTest = state;
  const prepared = source
    .replace("import { getAccessToken } from '../../features/auth/token-storage';", 'const getAccessToken = () => globalThis.analyticsTest.token;')
    .replace("import { API_URL } from '../api/base-url';", "const API_URL = '/api';")
    .replaceAll('import.meta.env', 'globalThis.analyticsTest.env');
  const globals = 'const {document,window,localStorage,sessionStorage,location,matchMedia,fetch,setTimeout,crypto} = globalThis.analyticsTest;\n'
    + 'const Date = class extends globalThis.Date { static now() { return globalThis.analyticsTest.now; } };\n';
  const compiled = ts.transpileModule(globals + prepared, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } });
  const api = await import(`data:text/javascript;base64,${Buffer.from(compiled.outputText).toString('base64')}#${moduleNumber++}`);
  const flush = async () => {
    state.timers.shift()?.();
    await setImmediate();
  };
  const login = () => {
    const user = uuid();
    state.token = `header.${Buffer.from(JSON.stringify({ sub: user })).toString('base64url')}.signature`;
    return user;
  };
  return { api, state, flush, login };
}

test('anonymous page views use a persistent browser id, dedicated endpoint and no credentials', async () => {
  const sharedStorage = storage();
  const { api, state, flush } = await setup(sharedStorage);
  api.trackGuestPageView('/');
  api.trackGuestPageView('/'); // React effect replay does not add a second view.
  state.location.pathname = `/reader/${uuid()}`;
  api.trackGuestPageView(state.location.pathname);
  await flush();
  assert.equal(state.requests.length, 1);
  const request = state.requests[0];
  assert.equal(request.url, '/api/analytics/guest/events');
  assert.equal(request.headers.Authorization, undefined);
  assert.equal(request.credentials, 'omit');
  assert.equal(request.body.events.length, 2);
  assert.equal(request.body.events[0].source, 'feed');
  assert.equal(request.body.events[1].source, 'reader');
  assert.equal(request.body.events[0].session_id, request.body.events[1].session_id);
  const second = await setup(sharedStorage);
  second.api.trackGuestPageView('/');
  await second.flush();
  assert.equal(second.state.requests[0].body.guest_id, request.body.guest_id);
});

test('guest translation correlates server action and viewed result without duplicate views', async () => {
  const { api, state, flush } = await setup();
  const paper = uuid();
  const headers = new Headers();
  const action = api.trackingHeaders(`/papers/${paper}/translate`, 'POST', {}, headers);
  assert.equal(headers.get('X-Research-Guest-ID'), state.localStorage.getItem('research.analytics.guest'));
  const response = new Response();
  api.bindTrackedResponse(response, action);
  api.rememberCompletedResponse(response, 'translated-fragment');
  api.trackResultViewed('translation', 'translated-fragment', paper);
  api.trackResultViewed('translation', 'translated-fragment', paper);
  await flush();
  const events = state.requests[0].body.events;
  assert.equal(events.length, 1);
  assert.equal(events[0].action_id, headers.get('X-Research-Action-ID'));
  assert.equal(events[0].session_id, headers.get('X-Research-Session-ID'));
});

test('sign-in and sign-out switch audience, discard queued cross-account events and reset sessions', async () => {
  const { api, state, flush, login } = await setup();
  api.trackGuestPageView('/');
  const originalGuest = state.localStorage.getItem('research.analytics.guest');
  const guestSession = JSON.parse(state.localStorage.getItem('research.analytics.session')).id;
  login();
  api.trackNavigation('paper_opened', uuid());
  await flush();
  assert.equal(state.requests[0].url, '/api/analytics/events');
  assert.equal(state.requests[0].body.events.length, 1);
  assert.equal(state.requests[0].body.guest_id, undefined);
  const userSession = state.requests[0].body.events[0].session_id;
  assert.notEqual(userSession, guestSession);
  const headers = new Headers();
  api.trackingHeaders(`/papers/${uuid()}/translate`, 'POST', {}, headers);
  assert.equal(headers.get('X-Research-Guest-ID'), null);
  state.token = null;
  api.trackGuestPageView('/');
  await flush();
  assert.equal(state.requests[1].body.guest_id, originalGuest);
  assert.notEqual(state.requests[1].body.events[0].session_id, userSession);
});

test('an idle guest gets a new session and disabled analytics sends no guest identity', async () => {
  const { api, state, flush } = await setup();
  api.trackGuestPageView('/');
  await flush();
  const first = state.requests[0].body.events[0].session_id;
  state.now += 31 * 60_000;
  api.trackGuestPageView('/');
  await flush();
  assert.notEqual(state.requests[1].body.events[0].session_id, first);
  const disabled = await setup(storage(), { VITE_ENABLE_ANALYTICS: 'false' });
  disabled.api.trackGuestPageView('/');
  const headers = new Headers();
  disabled.api.trackingHeaders(`/papers/${uuid()}/translate`, 'POST', {}, headers);
  assert.equal(headers.get('X-Research-Guest-ID'), null);
  assert.equal(disabled.state.timers.length, 0);
});

test('guest tracking survives blocked storage and ignores authenticated-only events', async () => {
  const blocked = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); } };
  const { api, state, flush } = await setup(blocked);
  state.sessionStorage = blocked;
  api.trackGuestPageView('/');
  api.trackNavigation('project_opened', uuid());
  api.trackResultAction('feedback', 'translation', 'fragment', uuid(), undefined, 1);
  await flush();
  assert.equal(state.requests.length, 1);
  assert.deepEqual(state.requests[0].body.events.map(event => event.event_type), ['page_viewed']);
});
