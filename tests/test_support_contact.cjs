const { test } = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '../app/static/js/support_contact.js'), 'utf8');

function setup(clipboardError = false) {
  const message = {
    value: '', focus() { this.focused = true; }, select() { this.selected = true; },
  };
  const copy = { addEventListener(event, handler) { this[event] = handler; } };
  const status = { textContent: '' };
  const written = [];
  const nodes = { message, copy, status };
  vm.runInNewContext(source, {
    document: { getElementById: id => nodes[id.replace('support-', '')] },
    navigator: { clipboard: { writeText: async text => {
      if (clipboardError) throw new Error('Permission denied');
      written.push(text);
    } } },
    window: { liff: { sendMessages: () => assert.fail('The help page must never send to the current chat') } },
  });
  return { message, copy, status, written };
}

test('copies valid input when requested and directs the user to the official account', async () => {
  const { message, copy, status, written } = setup();
  message.value = ' 検証用のお問い合わせ ';
  assert.deepEqual(written, []);
  await copy.click();
  assert.deepEqual(written, ['検証用のお問い合わせ']);
  assert.match(status.textContent, /公式LINE/);
});

test('rejects blank and overlong text', async () => {
  const { message, copy, written } = setup();
  for (const value of ['  ', 'a'.repeat(2001)]) {
    message.value = value;
    await copy.click();
  }
  assert.deepEqual(written, []);
  assert.ok(message.focused);
});

test('selects the draft for manual copying if clipboard access fails', async () => {
  const { message, copy, status, written } = setup(true);
  message.value = '検証用のお問い合わせ';
  await copy.click();
  assert.deepEqual(written, []);
  assert.ok(message.selected);
  assert.match(status.textContent, /公式LINE/);
});
