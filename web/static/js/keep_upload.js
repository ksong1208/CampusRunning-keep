/* 上传到 Keep —— 把生成好的 FIT 直接写进 Keep 账号
 *
 * 与「下载文件」并列：生成结果确认无误后，点这里直接上传，
 * 不需要再手动把文件导进 Keep。记录在 Keep 里显示为 App 自动生成。
 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { status: null, busy: false, login: null };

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

  function controls(busy) {
    state.busy = busy;
    const form = $('keep-login-form');
    if (form) {
      form.hidden = !!state.login;
      $('keep-logout').hidden = !state.login;
      $('keep-logout').disabled = busy;
      for (const field of form.elements) field.disabled = busy;
    }
    $('keep-auth').hidden = !!state.login;
    $('keep-auth').disabled = busy;
    const editing = form && ($('keep-mobile').value || $('keep-password').value);
    $('keep-upload-confirm').disabled = busy || (!state.login && (!state.status?.authed || !!editing));
  }

  async function login(event) {
    event.preventDefault();
    if (state.busy || state.login) return;
    state.status = null;
    const body = JSON.stringify({ mobile: $('keep-mobile').value.trim(), password: $('keep-password').value });
    $('keep-password').value = '';
    controls(true);
    setStatus('正在验证 Keep 账号…');
    try {
      const r = await fetch('/api/keep/login', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body, signal: AbortSignal.timeout(55000),
      });
      const d = await r.json();
      if (!r.ok || !d.login_id) {
        setStatus(d.error || '登录失败，请重试。', false);
        return;
      }
      state.login = d;
      $('keep-mobile').value = '';
      setStatus('已登录 · ' + d.account, true);
    } catch {
      setStatus('登录请求未完成，请稍后重试。', false);
    } finally {
      controls(false);
    }
  }

  async function logout() {
    if (state.busy || !state.login) return;
    controls(true);
    try {
      const r = await fetch('/api/keep/logout', {
        method: 'POST', body: '{}', signal: AbortSignal.timeout(8000),
        headers: { 'Content-Type': 'application/json', 'X-Keep-Session': state.login.login_id },
      });
      if (!r.ok) throw new Error();
      state.login = null;
      setStatus('已退出本次登录');
    } catch {
      setStatus('退出失败，请重试。', false);
    } finally {
      controls(false);
    }
  }

  async function refreshStatus() {
    if (state.busy) return;
    if (state.login) {
      setStatus('已登录 · ' + state.login.account, true);
      return;
    }
    state.status = null;
    controls(true);
    try {
      const r = await fetch('/api/keep/status', { signal: AbortSignal.timeout(8000) });
      const d = await r.json();
      state.status = d;
      if (d.authed) {
        setStatus(`已配置登录态${d.user ? ' · ' + d.user : ''}${d.expires ? ' · 到期 ' + d.expires : ''}`, true);
      } else {
        setStatus($('keep-login-form') ? '请登录 Keep 或读取已有登录态' : '未配置登录态');
      }
    } catch (e) {
      setStatus('读取登录态失败：' + e.message, false);
    } finally {
      controls(false);
    }
  }

  async function grabAuth() {
    if (state.busy) return;
    state.status = null;
    $('keep-login-form')?.reset();
    controls(true);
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
        state.status = d;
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
      controls(false);
    }
  }

  async function upload() {
    if (state.busy) return;
    if ($('keep-upload-confirm').disabled) return;
    const jobId = $('result-next').dataset.jobId;
    if (!jobId || $('result-next').disabled) {
      setStatus('当前结果已失效，请重新生成。', false);
      return;
    }
    controls(true);
    $('keep-log').textContent = '';
    log('开始上传…', 'muted');
    try {
      const r = await fetch('/api/keep/upload', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json',
          ...(state.login ? { 'X-Keep-Session': state.login.login_id } : {}) },
        body: JSON.stringify({ with_map: $('keep-with-map').checked, dedupe: true,
          job_id: jobId, password_login: !!state.login }),
        signal: AbortSignal.timeout(600000),
      });
      const d = await r.json();
      if (r.status === 401) state.login = null;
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
      controls(false);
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
    $('keep-login-form')?.addEventListener('submit', login);
    $('keep-login-form')?.addEventListener('input', () => controls(state.busy));
    $('keep-logout')?.addEventListener('click', logout);
    $('keep-upload-dialog').addEventListener('close', () => {
      $('keep-login-form')?.reset();
      controls(state.busy);
    });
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
