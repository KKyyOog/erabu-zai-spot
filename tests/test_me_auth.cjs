const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const template = fs.readFileSync(path.join(__dirname, '../app/templates/users/me.html'), 'utf8');
function source(name) {
  const start = template.search(new RegExp(`^  (?:async )?function ${name}\\(`, 'm'));
  assert.ok(start >= 0, name);
  const end = template.indexOf('\n  }', start) + 4;
  return template.slice(start, end);
}

function setup({ token = 'expired', inClient = false, loggedIn = true, status = 200 } = {}) {
  const calls = [];
  const storage = new Map();
  const context = vm.createContext({
    performance, Date, console, URLSearchParams,
    LIFF_LOGIN_ATTEMPT_KEY: 'attempt', LIFF_LOGIN_RETRY_DELAY_MS: 60000,
    LIFF_TRACE_ID: 'test', currentIdToken: 'stale', currentAuthMode: '',
    window: {
      LINE_LOGIN_ENABLED: true,
      location: { origin: 'https://example.com', pathname: '/users/me' },
      sessionStorage: {
        getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value),
        removeItem: key => storage.delete(key),
      },
    },
    document: { getElementById: () => ({ value: '', textContent: '' }) },
    liff: {
      isLoggedIn: () => loggedIn, isInClient: () => inClient,
      getIDToken: () => token,
      getDecodedIDToken: () => ({ exp: Date.now() / 1000 + (token === 'fresh' ? 3600 : -1) }),
      logout: () => { calls.push('logout'); loggedIn = false; },
      login: options => calls.push(['login', options.redirectUri]),
    },
    logLiffDebug() {}, getLiffDebugContext: () => ({}),
    restoreCachedLineIdentity: async () => false, initializeLiffClient: async () => true,
    setSubmitEnabled: value => calls.push(['submit', value]), setPageStatus() {},
    showUnavailableState: message => calls.push(['unavailable', message]),
    getCurrentLineProfile: async () => ({ userId: 'Utest' }),
    fetch: async () => { calls.push('fetch'); return { ok: status === 200, status, headers: {get: () => '12'}, json: async () => ({}) }; },
    setIdentityReadiness() {}, syncFriendshipStatus: async () => {},
    initMeFlow: async () => {},
    loadMeProfile: async () => calls.push('profile'),
  });
  context.window.liff = context.liff;
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../app/static/js/line-auth-common.js'), 'utf8'), context);
  context.window.LineAuth.clearRetry = () => {};
  context.window.LineAuth.showRetry = () => calls.push('retry');
  for (const name of ['clearLiffLoginAttempt', 'recentlyAttemptedLiffLogin', 'rememberLiffLoginAttempt',
    'liffLoginRedirectUrl', 'hasFreshIdToken', 'restartLineAuthentication', 'connectLineIdentity']) {
    vm.runInContext(source(name), context);
  }
  return { context, calls, storage };
}

for (const search of [
  '?liff.state=%2Fmaterials%2Fregister%2Fmaterial&state=test&liffClientId=test&liffRedirectUri=test&code=test',
  '?liff.state=%2Fmaterials%2Fregister%2Frequest',
  '?code=test&state=test',
]) {
  test(`callback initializes SDK before a saved session can show My Page: ${search}`, async () => {
    const {context, calls} = setup({token: 'fresh'});
    context.window.location.pathname = '/';
    context.window.location.search = search;
    context.restoreCachedLineIdentity = async () => { calls.push('cached profile'); return true; };
    // Primary redirect initialization remains pending while the SDK navigates.
    context.initializeLiffClient = () => { calls.push('SDK redirect'); return new Promise(() => {}); };
    context.connectLineIdentity(true);
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(calls, ['SDK redirect']);
    assert.equal(context.window.location.search, search);
  });
}

for (const token of ['expired', '']) {
  test(`unavailable token (${token}) restarts login without sending stale credentials`, async () => {
    const { context, calls } = setup({ token });
    assert.equal(await context.connectLineIdentity(true), true);
    assert.deepEqual(calls, [['submit', false], 'logout', ['login', 'https://example.com/users/me']]);
    assert.equal(context.currentIdToken, '');
    await context.connectLineIdentity(true);
    assert.equal(calls.filter(call => Array.isArray(call) && call[0] === 'login').length, 1);
    assert.equal(calls.at(-1)[0], 'unavailable');
  });
}

test('LIFF browser shows reopen guidance without logout or redirect', async () => {
  const { context, calls } = setup({ inClient: true });
  assert.equal(await context.connectLineIdentity(true), true);
  assert.equal(calls.at(-1)[0], 'unavailable');
  assert.match(calls.at(-1)[1], /画面を閉じて/);
  assert.equal(calls.length, 2);
});

test('optional authentication does not redirect for an expired token', async () => {
  const { context, calls } = setup();
  assert.equal(await context.connectLineIdentity(false), false);
  assert.deepEqual(calls, []);
});

test('fresh token loads profile and clears retry guard', async () => {
  const { context, calls, storage } = setup({ token: 'fresh' });
    storage.set('erabu_zai_spot_liff_login_attempted_at', String(Date.now()));
  assert.equal(await context.connectLineIdentity(true), true);
  assert.deepEqual(calls, ['fetch', 'profile']);
    assert.equal(storage.has('erabu_zai_spot_liff_login_attempted_at'), false);
});

test('profile starts while friendship confirmation is still pending', async () => {
  const { context, calls } = setup({ token: 'fresh' });
  let releaseFriendship;
  let profileStarted;
  const started = new Promise(resolve => { profileStarted = resolve; });
  context.syncFriendshipStatus = () => new Promise(resolve => { releaseFriendship = resolve; });
  context.loadMeProfile = async () => { calls.push('profile'); profileStarted(); };
  const connecting = context.connectLineIdentity(true);
  await started;
  assert.ok(releaseFriendship);
  assert.deepEqual(calls, ['fetch', 'profile']);
  releaseFriendship();
  assert.equal(await connecting, true);
});

test('server rejection restarts authentication before loading profile', async () => {
  const { context, calls } = setup({ token: 'fresh', status: 401 });
  assert.equal(await context.connectLineIdentity(true), true);
  assert.deepEqual(calls, ['fetch', ['submit', false], 'logout', ['login', 'https://example.com/users/me']]);
});

test('server failure does not trigger repeated logins', async () => {
  const { context, calls } = setup({ token: 'fresh', status: 500 });
  await assert.rejects(context.connectLineIdentity(true), /LINE authentication failed/);
  assert.deepEqual(calls, ['fetch']);
});

test('rate limiting explains the waiting time without restarting login', async () => {
  const {context, calls} = setup({token: 'fresh', status: 429});
  assert.equal(await context.connectLineIdentity(true), true);
  assert.equal(calls[0], 'fetch');
  assert.equal(calls[1][0], 'unavailable');
  assert.match(calls[1][1], /12秒/);
  assert.equal(calls.length, 2);
});

test('temporary outage offers retry without logout or clearing credentials', async () => {
  const {context, calls} = setup({token: 'fresh', status: 503});
  assert.equal(await context.connectLineIdentity(true), true);
  assert.deepEqual(calls, ['fetch', 'retry']);
  assert.equal(context.currentIdToken, 'stale');
});

test('network outage offers retry without logout', async () => {
  const {context, calls} = setup({token: 'fresh'});
  context.fetch = async () => { throw new TypeError('network unavailable'); };
  assert.equal(await context.connectLineIdentity(true), true);
  assert.deepEqual(calls, ['retry']);
});

test('verified page session skips LIFF and the separate session request', async () => {
  const {context, calls} = setup({token: 'expired'});
  context.verifiedUserId = 'Utest';
  context.fetch = async () => { throw new Error('no session request needed'); };
  context.loadCachedFriendshipStatus = async () => calls.push('saved friendship');
  context.loadMeProfile = async userId => calls.push(['profile', userId]);
  context.initializeLiffClient = async () => { throw new Error('LIFF must not initialize'); };
  vm.runInContext(source('restoreCachedLineIdentity'), context);
  assert.equal(await context.connectLineIdentity(true), true);
  assert.deepEqual(calls, ['saved friendship', ['profile', 'Utest']]);
  assert.equal(context.currentIdToken, '');
});

test('a page without a verified session falls back to LIFF', async () => {
  const {context, calls} = setup();
  context.verifiedUserId = '';
  context.initializeLiffClient = async () => { calls.push('initialize LIFF'); return false; };
  vm.runInContext(source('restoreCachedLineIdentity'), context);
  assert.equal(await context.connectLineIdentity(true), false);
  assert.deepEqual(calls, ['initialize LIFF']);
});

for (const search of ['?tab=profile', '?tab=materials', '?match=123', '?notification_required=1']) {
  test(`profile and requested tab display before delayed activity: ${search}`, async () => {
    const {context} = setup({token: 'fresh'});
    const events = [];
    let releaseActivity;
    context.window.location.search = search;
    context.pageParams = new URLSearchParams(search);
    context.requestedTab = context.pageParams.get('notification_required') === '1' ? 'profile' : context.pageParams.get('tab');
    context.userSelectedTab = false;
    context.setIdentityFields = () => {};
    context.fillUserForm = () => events.push('profile filled');
    context.fillContactCard = () => {};
    context.selectPageTab = name => events.push(name);
    const profileActions = {hidden: true};
    const getElement = context.document.getElementById;
    context.document.getElementById = id => id === 'profile-actions' ? profileActions : getElement(id);
    context.fetch = async () => ({ok: true, status: 200,
      json: async () => ({ok: true, exists: true, user: {}, contact_card: {}})});
    const started = new Promise(resolve => {
      context.loadMeActivity = () => {
        events.push('activity started');
        resolve();
        return new Promise(finish => { releaseActivity = finish; });
      };
    });
    vm.runInContext(source('loadMeProfile'), context);
    const loading = context.loadMeProfile('Utest');
    await started;
    const expectedTab = search.includes('materials') ? 'materials' : search.includes('match=') ? 'matches' : 'profile';
    assert.equal(profileActions.hidden, false);
    assert.deepEqual(events, ['profile filled', expectedTab, 'activity started']);
    releaseActivity();
    await loading;
  });
}
