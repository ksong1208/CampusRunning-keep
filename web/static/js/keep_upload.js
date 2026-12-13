/* 上传到 Keep —— 把生成好的 FIT 直接写进 Keep 账号
 *
 * 与「下载文件」并列：生成结果确认无误后，点这里直接上传，
 * 不需要再手动把文件导进 Keep。记录在 Keep 里显示为 App 自动生成。
 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { status: null, busy: false };

  function log(text, level) {
    const box = $('keep-log');
    if (!box) return;
    const line = document.createElement('div');
    line.className = 'keep-log-line' + (level ? ' is-' + level : '');
    line.textContent = text;
    box.appendChild(line);
    box.scrollTop = box.scrollHeight;
  }

  function setStatus(text, ok) {
    const el = $('keep-status');
    if (!el) return;
    el.textContent = text;
    el.className = 'keep-status' + (ok === true ? ' is-ok' : ok === false ? ' is-bad' : '');
  }

  async function refreshStatus() {
    try {
      const r = await fetch('/api/keep/status', { signal: AbortSignal.timeout(8000) });
      const d = await r.json();
      state.status = d;
      if (d.authed) {
        setStatus(`已配置登录态${d.user ? ' · ' + d.user : ''}${d.expires ? ' · 到期 ' + d.expires : ''}`, true);
      } else {
        setStatus('未配置登录态：点「读取登录态」，或手动粘贴 Authorization', null);
      }
    } catch (e) {
      setStatus('读取登录态状态失败：' + e.message, false);
    }
  }

  async function grabAuth() {
    if (state.busy) return;
    state.busy = true;
    $('keep-auth').disabled = true;
    setStatus('正在从模拟器读取登录态…', null);
    try {
      const r = await fetch('/api/keep/auth', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
        signal: AbortSignal.timeout(120000),
      });
      const d = await r.json();
      if (d.ok) {
        setStatus(`登录态有效${d.user ? ' · ' + d.user : ''}${d.expires ? ' · 到期 ' + d.expires : ''}`, true);
        log('登录态已读取 ✓ ' + (d.message || ''), 'ok');
      } else {
        setStatus('读取失败：' + (d.message || '未知原因'), false);
        log('读取失败：' + (d.message || ''), 'bad');
        log('排查：MuMu 需打开 ROOT + ADB 调试；Keep 已登录并打开过一次', 'muted');
      }
    } catch (e) {
      setStatus('读取异常：' + e.message, false);
    } finally {
      state.busy = false;
      $('keep-auth').disabled = false;
    }
  }

  async function upload() {
    if (state.busy) return;
    const btn = $('keep-upload-confirm');
    state.busy = true;
    btn.disabled = true;
    $('keep-log').textContent = '';
    log('开始上传…', 'muted');
    try {
      const r = await fetch('/api/keep/upload', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ with_map: $('keep-with-map').checked, dedupe: true }),
        signal: AbortSignal.timeout(600000),
      });
      const d = await r.json();
      (d.logs || []).forEach((item) => log(item.message, item.level === 'success' ? 'ok'
        : item.level === 'error' ? 'bad' : item.level === 'muted' ? 'muted' : null));
      if (d.error) {
        log('上传中断：' + d.error, 'bad');
        setStatus('上传失败：' + d.error, false);
      } else {
        const summary = `上传完成：成功 ${d.okCount || 0} 条` +
          (d.failCount ? `，失败 ${d.failCount} 条` : '');
        log(summary, d.failCount ? 'bad' : 'ok');
        setStatus(summary, d.failCount === 0);
      }
    } catch (e) {
      log('上传异常：' + e.message, 'bad');
    } finally {
      state.busy = false;
      btn.disabled = false;
    }
  }

  function openDialog() {
    const dlg = $('keep-upload-dialog');
    if (!dlg) return;
    // 关闭按钮自己绑：workbench.js 是在脚本执行时一次性 querySelectorAll
    // 绑定 [data-close-dialog] 的，本弹窗位于 </body> 前、晚于那些脚本，
    // 不自己绑就会出现「× 和 关闭 都没反应」。
    if (!dlg.dataset.bound) {
      dlg.querySelectorAll('[data-close-dialog]').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.preventDefault();
          dlg.close();
        });
      });
      dlg.addEventListener('click', (e) => {
        if (e.target === dlg) dlg.close();   // 点遮罩关闭
      });
      dlg.dataset.bound = '1';
    }
    $('keep-log').textContent = '';
    refreshStatus();
    if (typeof dlg.showModal === 'function') dlg.showModal();
    else dlg.setAttribute('open', '');
  }

  function init() {
    const entry = $('keep-upload');
    const next = $('result-next');
    if (!entry) return;

    entry.addEventListener('click', openDialog);
    $('keep-auth').addEventListener('click', grabAuth);
    $('keep-upload-confirm').addEventListener('click', upload);

    // 生成结果可用性跟着「下载文件 / 载入手表」按钮走
    if (next && window.MutationObserver) {
      const sync = () => { entry.disabled = next.disabled; };
      new MutationObserver(sync).observe(next, { attributes: true, attributeFilter: ['disabled'] });
      sync();
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
