'use strict';
const $ = (selector) => document.querySelector(selector);

document.querySelectorAll('[data-confirm]').forEach(button => {
  button.addEventListener('click', ev => {
    if (!window.confirm(button.dataset.confirm)) ev.preventDefault();
  });
});

document.querySelectorAll('[data-toggle-sidebar]').forEach(button => {
  button.addEventListener('click', () => $('#adminSidebar')?.classList.toggle('open'));
});

document.querySelectorAll('[data-copy-url]').forEach(button => {
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(location.href);
      const old = button.textContent;
      button.textContent = '복사 완료 ✓';
      setTimeout(() => { button.textContent = old; }, 2000);
    } catch { window.prompt('아래 주소를 복사해 주세요.', location.href); }
  });
});

const editor = $('#richEditor');
if (editor) {
  const form = $('#editorForm');
  const bodyField = $('#bodyField');
  const hint = $('#uploadHint');
  let savedRange = null;
  function saveSelection() {
    const selection = window.getSelection();
    if (selection?.rangeCount && editor.contains(selection.anchorNode)) savedRange = selection.getRangeAt(0).cloneRange();
  }
  function focusEditor() {
    editor.focus();
    if (!savedRange) return;
    const selection = window.getSelection();
    selection.removeAllRanges();
    try { selection.addRange(savedRange); } catch { /* invalid range after content change */ }
  }
  editor.addEventListener('mouseup', saveSelection);
  editor.addEventListener('keyup', saveSelection);
  editor.addEventListener('paste', event => {
    // 다른 사이트에서 복사한 HTML 코드가 그대로 들어오지 않게 텍스트만 붙여 넣습니다.
    event.preventDefault();
    const text = event.clipboardData.getData('text/plain');
    document.execCommand('insertText', false, text);
  });
  document.querySelectorAll('[data-cmd]').forEach(button => {
    button.addEventListener('click', () => { focusEditor(); document.execCommand(button.dataset.cmd, false, null); saveSelection(); });
  });
  document.querySelectorAll('[data-block]').forEach(button => {
    button.addEventListener('click', () => { focusEditor(); document.execCommand('formatBlock', false, button.dataset.block); saveSelection(); });
  });
  $('[data-insert-link]')?.addEventListener('click', () => {
    const url = window.prompt('연결할 주소를 입력해 주세요. (https://)', 'https://');
    if (!url) return;
    if (!/^https?:\/\//i.test(url)) { alert('https:// 또는 http:// 주소만 사용할 수 있습니다.'); return; }
    focusEditor(); document.execCommand('createLink', false, url); saveSelection();
  });
  $('[data-insert-table]')?.addEventListener('click', () => {
    focusEditor();
    document.execCommand('insertHTML', false, '<table><thead><tr><th>항목</th><th>내용</th></tr></thead><tbody><tr><td>항목 1</td><td>설명을 입력하세요.</td></tr><tr><td>항목 2</td><td>설명을 입력하세요.</td></tr></tbody></table><p><br></p>');
    saveSelection();
  });
  $('#editorImage')?.addEventListener('change', async (event) => {
    const img = event.target.files?.[0];
    if (!img) return;
    if (img.size > 3*1024*1024) { hint.textContent = '3MB 이하의 이미지만 업로드할 수 있습니다.'; return; }
    hint.textContent = '이미지 업로드 중...';
    const fd = new FormData(); fd.append('file', img);
    try {
      const result = await fetch('/admin/upload', {method:'POST', body:fd, headers:{'X-CSRF-Token':form.elements.csrf.value}});
      const json = await result.json();
      if (!result.ok) throw Error(json.error || '업로드 실패');
      focusEditor();
      const imageTag = document.createElement('img');
      imageTag.src = json.url;
      imageTag.alt = '가이드 이미지';
      document.execCommand('insertHTML', false, imageTag.outerHTML + '<p><br></p>');
      hint.textContent = '이미지를 추가했습니다.';
    } catch (error) { hint.textContent = error.message || '업로드할 수 없습니다.'; }
    event.target.value = '';
  });
  form.addEventListener('submit', () => { bodyField.value = editor.innerHTML; });
  const modal = $('#previewModal');
  $('[data-preview]')?.addEventListener('click', () => {
    $('#previewBody').innerHTML = editor.innerHTML;
    modal.hidden = false;
  });
  $('[data-close-preview]')?.addEventListener('click', () => { modal.hidden = true; });
  modal?.addEventListener('click', event => { if (event.target === modal) modal.hidden = true; });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && modal) modal.hidden = true; });
}
