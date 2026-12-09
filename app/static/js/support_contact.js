(() => {
  'use strict';
  const message = document.getElementById('support-message');
  const send = document.getElementById('support-send');
  const copy = document.getElementById('support-copy');
  const status = document.getElementById('support-status');
  if (!message || !send || !copy || !status) return;
  let sending = false;
  let sentText = null;
  const unavailable = 'この画面からは自動送信できません。内容をコピーして公式LINEのトークに貼り付けて送るか、公式LINEのトークからアプリを開き直してください。';
  const readMessage = () => {
    const text = message.value.trim();
    if (!text || text.length > 2000) {
      status.textContent = text ? 'お問い合わせは2,000文字以内で入力してください。' : 'お問い合わせ内容を入力してください。';
      message.focus();
      return null;
    }
    return text;
  };
  async function initialize() {
    try {
      if (!window.LINE_LOGIN_ENABLED || !window.LIFF_ID) return false;
      if (!await window.waitForLiffSdk()) return false;
      await window.LineAuth.initialize(window.LIFF_ID);
      if (!window.liff.isInClient() || !window.liff.isLoggedIn()
        || !['utou', 'group', 'room'].includes(window.liff.getContext()?.type)) return false;
      const permission = await window.liff.permission.query('chat_message.write');
      return permission.state === 'granted';
    } catch (_) { return false; }
  }
  const ready = initialize().then(available => {
    send.disabled = !available;
    status.textContent = available ? '入力後に「送信する」を押してください。' : unavailable;
    return available;
  });
  message.addEventListener('input', () => {
    if (sentText !== null && message.value.trim() !== sentText) {
      sentText = null;
      ready.then(available => { if (!sending) send.disabled = !available; });
      status.textContent = '内容を変更しました。送信する前にご確認ください。';
    }
  });
  send.addEventListener('click', async () => {
    if (sending) return;
    const text = readMessage();
    if (text === null || text === sentText) return;
    sending = true;
    send.disabled = true;
    message.readOnly = true;
    try {
      if (!await ready) { status.textContent = unavailable; return; }
      status.textContent = 'LINEのトークに送信しています。';
      await window.liff.sendMessages([{type: 'text', text: '【えらぶ材すぽっとへのお問い合わせ】\n' + text}]);
      sentText = text;
      status.textContent = 'LINEのトークに送信しました。トークに戻ってご確認ください。';
    } catch (error) {
      status.textContent = String(error?.code) === '403'
        ? unavailable
        : '送信を確認できませんでした。内容は残しています。二重送信を防ぐため、LINEのトークを確認してから再度お試しください。';
    } finally {
      sending = false;
      message.readOnly = false;
      send.disabled = sentText !== null || !await ready;
    }
  });
  copy.addEventListener('click', async () => {
    const text = readMessage();
    if (text === null) return;
    try {
      await navigator.clipboard.writeText(text);
      status.textContent = 'コピーしました。公式LINEのトークに貼り付けて送ってください。';
    } catch (_) {
      message.focus();
      message.select();
      status.textContent = '自動でコピーできませんでした。選択した文章をコピーして、公式LINEのトークに貼り付けてください。';
    }
  });
})();
