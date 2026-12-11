const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const template = fs.readFileSync(path.join(__dirname, '../app/templates/users/me.html'), 'utf8');
function source(name) {
  const start = template.indexOf(`  function ${name}(`);
  assert.ok(start >= 0);
  return template.slice(start, template.indexOf('\n  }', start) + 4);
}
function setup(userId = 'owner') {
  const nodes = new Map();
  const context = vm.createContext({
    currentIdToken: '', currentMaterials: [],
    matchStatusOptions: ['未対応', '連絡・調整中', '成立', '辞退'],
    getMaterialImageUrls: () => [], formatDateJp: value => value || '',
    document: { getElementById: id => {
      if (!nodes.has(id)) nodes.set(id, {value: userId, innerHTML: ''});
      return nodes.get(id);
    } },
  });
  for (const name of ['escapeHtml', 'renderOptions', 'renderMaterialCard', 'renderMaterials']) {
    vm.runInContext(source(name), context);
  }
  return {context, nodes};
}
test('material cards render without matching context and escape user text', () => {
  const {context, nodes} = setup();
  context.renderMaterials([{material_id: 'm1', title: '<script>bad()</script>', effective_status: 'active'}], 'owner');
  const html = nodes.get('materials-container').innerHTML;
  assert.ok(html.includes('/materials/m1/close'));
  assert.ok(!html.includes('<script>'));
});
test('login preserves matching link but removes authentication callback parameters', () => {
  const context = vm.createContext({URLSearchParams, window: { location: {
    origin: 'https://example.com', pathname: '/users/me',
    search: '?tab=matches&match=match1&refresh=1&code=secret&state=secret&redirect=https://other.example'
  }}});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../app/static/js/line-auth-common.js'), 'utf8'), context);
  vm.runInContext(source('liffLoginRedirectUrl'), context);
  assert.equal(context.liffLoginRedirectUrl(), 'https://example.com/users/me?tab=matches&match=match1&refresh=1');
});
