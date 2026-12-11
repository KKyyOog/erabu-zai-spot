const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = name => fs.readFileSync(path.join(__dirname, '../app/static/js', name), 'utf8');

test('preview only exposes verified settlement names from full addresses', () => {
  const cases = JSON.parse(fs.readFileSync(path.join(__dirname, 'location_cases.json'), 'utf8'));
  const context = vm.createContext({window: {PUBLIC_SETTLEMENTS: {
    '和泊町': ['国頭', '上手々知名', '和', '和泊'], '知名町': ['田皆'],
  }}});
  vm.runInContext(read('public_location.js'), context);
  for (const [value, expected] of cases) assert.equal(context.window.publicLocation(value), expected, value);
});

test('CSRF refresh replaces the page token before updating the form', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/templates/base.html'), 'utf8');
  const start = source.indexOf('window.refreshCsrfToken =');
  const end = source.indexOf('\n    };', start) + 7;
  const form = {}, requests = [];
  let updated = 0;
  const context = vm.createContext({AbortController, setTimeout, clearTimeout, window: {CSRF_TOKEN: 'stale', ensureCsrfToken(target) {
    assert.equal(target, form);
    assert.equal(this.CSRF_TOKEN, 'current');
    updated++;
  }}, fetch: async (url, options) => {
    requests.push({url, options});
    return {ok: true, json: async () => ({csrf_token: 'current'})};
  }});
  vm.runInContext(source.slice(start, end), context);
  await context.window.refreshCsrfToken(form);
  assert.equal(updated, 1);
  assert.equal(requests[0].url, '/link/csrf');
  assert.equal(requests[0].options.credentials, 'same-origin');
  assert.equal(requests[0].options.cache, 'no-store');
  context.fetch = async () => ({ok: true, json: async () => ({})});
  await assert.rejects(context.window.refreshCsrfToken(form));
  assert.equal(updated, 1);
});

test('CSRF refresh aborts a stalled request or body, clears timers, and permits retry', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/templates/base.html'), 'utf8');
  const start = source.indexOf('window.refreshCsrfToken =');
  const end = source.indexOf('\n    };', start) + 7;
  for (const stage of ['request', 'body']) {
    let timeout, cleared = 0, updated = 0, signal;
    const context = vm.createContext({AbortController,
      setTimeout(fn, ms) { assert.equal(ms, 10000); timeout = fn; return 1; },
      clearTimeout(id) { assert.equal(id, 1); cleared++; },
      window: {CSRF_TOKEN: 'old', ensureCsrfToken() { updated++; }},
      fetch: async (_, options) => {
        signal = options.signal;
        const pending = () => new Promise((resolve, reject) => {
          if (signal.aborted) { reject(new Error('aborted')); return; }
          signal.addEventListener('abort', () => reject(new Error('aborted')));
        });
        return stage === 'request' ? pending() : {ok: true, json: pending};
      },
    });
    vm.runInContext(source.slice(start, end), context);
    const pending = context.window.refreshCsrfToken({});
    await Promise.resolve();
    timeout();
    await assert.rejects(pending, /aborted/);
    assert.equal(signal.aborted, true);
    assert.equal(cleared, 1);
    assert.equal(context.window.CSRF_TOKEN, 'old');
    assert.equal(updated, 0);
    context.fetch = async () => ({ok: true, json: async () => ({csrf_token: 'new'})});
    await context.window.refreshCsrfToken({});
    assert.equal(cleared, 2);
    assert.equal(updated, 1);
  }
});

for (const scenario of [
  {name: 'registered', status: 200, body: {exists: true}, ready: true, state: 'registered'},
  {name: 'unregistered', status: 200, body: {exists: false}, state: 'unregistered', redirect: true},
  {name: 'missing registration result', status: 200, body: {}, state: 'error'},
  {name: 'invalid registration result', status: 200, body: {exists: 'false'}, state: 'error'},
  {name: 'authentication rejected', status: 401, body: {exists: false}, restart: true},
  {name: 'server error', status: 500, body: {exists: false}, state: 'error'},
  {name: 'temporary outage', status: 503, retry: true},
  {name: 'network error', networkError: true, state: 'error'},
]) {
  test(`posting redirects to My Page only for confirmed missing registration: ${scenario.name}`, async () => {
    const source = read('liff.js');
    const start = source.indexOf('async function confirmUserRegistration(');
    const redirects = [], states = [], actions = [];
    const context = vm.createContext({
      console: {warn() {}}, LIFF_TRACE_ID: 'test',
      window: {REQUIRE_USER_REGISTRATION: true, USER_REGISTRATION_URL: '/users/me?tab=profile',
        location: {replace: url => redirects.push(url)},
        LineAuth: {showRetry: () => actions.push('retry')}},
      document: {querySelector: () => null},
      setUserRegistrationState: state => states.push(state), setLineAuthControls() {},
      notifyUserRegistrationConfirmed() {}, logToServer() {},
      restartLineAuthentication: () => actions.push('restart'),
      fetch: async () => {
        if (scenario.networkError) throw new Error('offline');
        return {ok: scenario.status === 200, status: scenario.status, json: async () => scenario.body};
      },
    });
    vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), context);
    assert.equal(await context.confirmUserRegistration('owner'), scenario.ready === true);
    assert.deepEqual(redirects, scenario.redirect ? ['/users/me?tab=profile'] : []);
    assert.deepEqual(states, scenario.state ? [scenario.state] : []);
    assert.deepEqual(actions, scenario.restart ? ['restart'] : scenario.retry ? ['retry'] : []);
  });
}

test('registration check delivers location in the same authenticated response', async () => {
  const text = read('liff.js');
  const start = text.indexOf('async function confirmUserRegistration(');
  const requests = [], events = [];
  const location = {area: '和泊町', address: '拠点'};
  const context = vm.createContext({
    window: {REQUIRE_USER_REGISTRATION: true, getCachedUserRegistration: () => true},
    document: {querySelector: () => ({})}, LIFF_TRACE_ID: 'test',
    setUserRegistrationState() {}, logToServer() {},
    notifyUserRegistrationConfirmed: (...args) => events.push(args),
    fetch: async (url, options) => {
      requests.push({url, options});
      return {ok: true, status: 200, json: async () => ({exists: true, profile_location: location})};
    },
  });
  vm.runInContext(text.slice(start, text.indexOf('\n}', start) + 2), context);
  assert.equal(await context.confirmUserRegistration('owner'), true);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, '/users/check/owner?include=location');
  assert.equal(requests[0].options.credentials, 'same-origin');
  assert.deepEqual(events, [['owner', location]]);
});

test('registration location event fills the form without another profile request', () => {
  const handlers = {}, locationInput = {}, customInput = {addEventListener() {}, value: ''}, label = {};
  const root = {dataset: {}, querySelectorAll: () => [], closest: () => null,
    querySelector: selector => ({
      'input[name="location"]': locationInput,
      '[data-custom-location-panel]': {}, '[data-custom-location]': customInput,
      '[data-profile-location-label]': label,
      'input[name="location_source"]:checked': {value: 'profile'},
    })[selector]};
  const context = vm.createContext({document: {querySelector: () => root},
    window: {addEventListener: (name, fn) => { handlers[name] = fn; }},
    fetch: () => { throw new Error('unexpected profile request'); },
  });
  vm.runInContext(read('material_registration.js'), context);
  handlers['user-registration-confirmed']({detail: {userId: 'owner', profileLocation: {area: '和泊町', address: '拠点'}}});
  assert.equal(locationInput.value, '和泊町 拠点');
  assert.equal(label.textContent, '和泊町 拠点');
});

test('custom location survives profile loading and switching through submission', () => {
  const handlers = {}, formHandlers = {}, radioHandlers = [];
  let source = 'profile';
  const locationInput = {}, customPanel = {}, profileLabel = {};
  const customInput = {value: '', addEventListener(name, handler) { handlers[name] = handler; }};
  const root = {dataset: {}, closest: () => ({addEventListener(name, handler) { formHandlers[name] = handler; }}),
    querySelectorAll: () => [0, 1].map(() => ({addEventListener(name, handler) { radioHandlers.push(handler); }})),
    querySelector: selector => ({
      'input[name="location"]': locationInput, '[data-custom-location-panel]': customPanel,
      '[data-custom-location]': customInput, '[data-profile-location-label]': profileLabel,
      'input[name="location_source"]:checked': {value: source},
    })[selector]};
  const context = vm.createContext({document: {querySelector: () => root},
    window: {addEventListener(name, handler) { handlers[name] = handler; }}});
  vm.runInContext(read('material_registration.js'), context);
  source = 'custom'; radioHandlers[0]();
  assert.equal(customInput.required, true);
  assert.equal(customPanel.hidden, false);
  customInput.value = '  知名町 別の現場  '; handlers.input();
  handlers['user-registration-confirmed']({detail: {userId: 'owner', profileLocation: {address: '和泊町'}}});
  assert.equal(locationInput.value, '知名町 別の現場');
  source = 'profile'; radioHandlers[0]();
  assert.equal(locationInput.value, '和泊町');
  assert.equal(customInput.required, false);
  source = 'custom'; radioHandlers[0]();
  formHandlers.submit({preventDefault() { throw new Error('valid custom location rejected'); }});
  assert.equal(locationInput.value, '知名町 別の現場');
});

test('confirmation waits for image preparation and prevents duplicate submission', async () => {
  const nodes = [];
  const node = tag => ({tag, handlers: {}, children: [], textContent: '',
    setAttribute() {}, append(...children) { this.children.push(...children); },
    addEventListener(name, handler) { this.handlers[name] = handler; },
    close() { this.handlers.close?.(); },
  });
  const submit = node('button'), form = node('form');
  let sent = 0, prepared = 0, release;
  const pending = new Promise(resolve => { release = resolve; });
  form.querySelector = () => submit;
  form.requestSubmit = () => {
    const event = {defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }};
    form.handlers.submit(event);
    if (!event.defaultPrevented) sent++;
  };
  const context = vm.createContext({
    window: {addEventListener() {}, preparePostImages: () => { prepared++; return pending; },
      refreshCsrfToken: async target => { assert.equal(target, form); assert.equal(sent, 0); }},
    document: {querySelectorAll: selector => {
      assert.equal(selector, 'form[data-requires-user-registration]');
      return [form];
    }, querySelector: () => node('main'),
      createElement: tag => { const result = node(tag); nodes.push(result); return result; }},
    URL: {revokeObjectURL() {}}, queueMicrotask,
  });
  vm.runInContext(read('post_preview.js'), context);
  const confirm = nodes.find(n => n.textContent === 'この内容で投稿する');
  const first = confirm.handlers.click();
  await confirm.handlers.click();
  assert.equal(prepared, 1);
  assert.equal(sent, 0);
  assert.equal(confirm.disabled, true);
  let cancelled = false;
  nodes.find(n => n.tag === 'dialog').handlers.cancel({preventDefault() { cancelled = true; }});
  assert.equal(cancelled, true);
  release(); await first;
  assert.equal(sent, 1);
  assert.equal(confirm.disabled, false);
  context.window.refreshCsrfToken = async () => { throw new Error('offline'); };
  await confirm.handlers.click();
  assert.equal(sent, 1);
  assert.equal(confirm.disabled, false);
  assert.equal(nodes.find(n => n.textContent.startsWith('送信の準備ができませんでした')).hidden, false);
  context.window.refreshCsrfToken = async () => {};
  await confirm.handlers.click();
  assert.equal(sent, 2);
});
