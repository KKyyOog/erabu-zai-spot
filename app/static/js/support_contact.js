(() => {
  'use strict';
  const message = document.getElementById('support-message');
  const copy = document.getElementById('support-copy');
  const status = document.getElementById('support-status');
  if (!message || !copy || !status) return;

  copy.addEventListener('click', async () => {
    const text = message.value.trim();
    if (!text || text.length > 2000) {
      status.textContent = text ? 'お問い合わせは2,000文字以内で入力してください。' : 'お問い合わせ内容を入力してください。';
      message.focus();
      return;
    }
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
