// Only publish names from the same verified settlement list used by the server.
window.publicLocation = function publicLocation(input) {
  let value = String(input || '').normalize('NFKC').replace(/\s+/g, '');
  if (value === '島内どこでも可') return value;
  value = value.replace(/^(?:〒)?[0-9]{3}[-ー−]?[0-9]{4}/, '');
  const prefix = /^(?:鹿児島県|大島郡|沖永良部島)+/;
  value = value.replace(prefix, '');
  const settlements = window.PUBLIC_SETTLEMENTS || {};
  const town = Object.keys(settlements).find(name => value.startsWith(name)) || '';
  if (town) {
    value = value.slice(town.length).replace(prefix, '');
    if (value.startsWith(town)) value = value.slice(town.length);
  }
  value = value.replace(/^(?:大字|字)/, '');
  for (const [candidateTown, names] of Object.entries(settlements)) {
    if (town && town !== candidateTown) continue;
    const name = [...names].sort((a, b) => b.length - a.length).find(name => value.startsWith(name));
    if (name) return `${candidateTown} ${name}`;
  }
  return town || '場所は問い合わせ後に相談';
};
