const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require('node:path').join(__dirname, '../app/static/js/support_contact.js'), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));
async function setup(overrides = {}) {
  const nodes = Object.fromEntries(['message', 'send', 'copy', 'status'].map(name => [name, {
    value: '', disabled: name === 'send', handlers: {}, textContent: '',
    addEventListener(event, handler) { this.handlers[event] = handler; },
    focus() {}, select() { this.selected = true; },
  }]));
  const calls = [], copied = [];
  const liff = {isInClient: () => true, isLoggedIn: () => true,
    getContext: () => ({type: 'utou'}), permission: {query: async name => { assert.equal(name, 'chat_message.write'); return {state: 'granted'}; }},
    sendMessages: async messages => { calls.push(messages); }, ...overrides};
  vm.runInNewContext(source, {document: {getElementById: id => nodes[id.replace('support-', '')]},
    navigator: {clipboard: {writeText: async text => copied.push(text)}},
    window: {LINE_LOGIN_ENABLED: true, LIFF_ID: 'test', waitForLiffSdk: async () => true,
      LineAuth: {initialize: async () => {}}, liff},
  });
  await flush();
  return {nodes, calls, copied, click: () => nodes.send.handlers.click()};
}
test('sends entered text only after a click and prevents repeat submission', async () => {
  const {nodes, calls, click} = await setup();
  assert.equal(calls.length, 0);
  nodes.message.value = 'お問い合わせの本文';
  await click(); await click();
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0].text, '【えらぶ材すぽっとへのお問い合わせ】\nお問い合わせの本文');
  assert.equal(nodes.send.disabled, true);
  assert.match(nodes.status.textContent, /送信しました/);
  nodes.message.value = '別の質問'; nodes.message.handlers.input(); await flush();
  assert.equal(nodes.send.disabled, false);
});
test('blank and overlong input never send', async () => {
  const {nodes, calls, click} = await setup();
  nodes.message.value = '  '; await click();
  nodes.message.value = 'a'.repeat(2001); await click();
  assert.equal(calls.length, 0);
});
test('external browser, missing permission, and non-chat context cannot send', async () => {
  for (const overrides of [{isInClient: () => false}, {permission: {query: async () => ({state: 'unavailable'})}}, {getContext: () => ({type: 'external'})}]) {
    const {nodes, calls, copied, click} = await setup(overrides);
    assert.equal(nodes.send.disabled, true);
    nodes.message.value = '残す内容'; await click();
    assert.equal(calls.length, 0);
    assert.equal(nodes.message.value, '残す内容');
    await nodes.copy.handlers.click();
    assert.deepEqual(copied, ['残す内容']);
  }
});
test('failure retains input and does not retry automatically', async () => {
  let count = 0;
  const {nodes, click} = await setup({sendMessages: async () => { count++; throw {code: '403'}; }});
  nodes.message.value = '残す内容'; await click();
  assert.equal(count, 1); assert.equal(nodes.message.value, '残す内容');
  assert.equal(nodes.message.readOnly, false); assert.match(nodes.status.textContent, /コピー/);
});
test('repeated clicks during a pending send send only once', async () => {
  let finish, count = 0;
  const {nodes, click} = await setup({sendMessages: () => { count++; return new Promise(resolve => { finish = resolve; }); }});
  nodes.message.value = '質問';
  const pending = click(); await flush(); await click();
  assert.equal(count, 1); assert.equal(nodes.message.readOnly, true);
  finish(); await pending;
});
