/*
 * SIU 2.3 Studio · 安装/修改/版本弹窗层（studio_ui/install.js）
 * 负责：预览 → 确认安装；指令 → diff → 确认升级；版本列表 → 回滚。
 * 依赖注入：api（SIUStudio.api 封装）、hooks { onDone, toast, closeModal }。
 * 对外全局：window.SIUStudioInstall。IIFE 包裹，ES5 保守语法。
 * 约定：用户数据一律 textContent 赋值；禁止 innerHTML 拼数据。
 */
(function () {
  'use strict';

  var deps = { api: null, hooks: {} };
  var modal = null;
  var pending = null;

  var CSS_VARS = {
    fg: 'var(--fg, #26241d)',
    bg: 'var(--bg, #fffdf8)',
    line: 'var(--line, var(--border, #e2ded3))',
    muted: 'var(--muted, #8b877d)',
    soft: 'var(--surface-soft, #faf8f2)',
    hover: 'var(--surface-hover, #eae7de)'
  };

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function safeText(v) {
    if (v === null || v === undefined) return '';
    if (typeof v === 'boolean') return v ? '是' : '否';
    return String(v);
  }

  function toast(msg) {
    var h = deps.hooks && deps.hooks.toast;
    if (typeof h === 'function') { h(msg); return; }
    var box = el('div', 'siu-toast', msg);
    box.style.cssText = 'position:fixed;left:50%;bottom:48px;transform:translateX(-50%);' +
      'background:' + CSS_VARS.soft + ';color:' + CSS_VARS.fg + ';' +
      'border:1px solid ' + CSS_VARS.line + ';border-radius:10px;padding:9px 14px;' +
      'font-size:13px;z-index:10000;max-width:80%;text-align:center;';
    document.body.appendChild(box);
    setTimeout(function () { if (box.parentNode) box.parentNode.removeChild(box); }, 2200);
  }

  function injectStyle() {
    if (document.getElementById('siu-studio-install-style')) return;
    var css = [
      '.siu-modal-mask{position:fixed;inset:0;background:rgba(0,0,0,.35);display:flex;align-items:center;justify-content:center;z-index:9999;padding:16px;}',
      '.siu-modal-card{width:min(560px,100%);max-height:85vh;overflow:auto;background:' + CSS_VARS.bg + ';' +
        'border:1px solid ' + CSS_VARS.line + ';border-radius:16px;display:grid;grid-template-rows:auto 1fr auto;}',
      '.siu-modal-head{display:flex;align-items:center;gap:10px;padding:14px 16px;border-bottom:1px solid ' + CSS_VARS.line + ';}',
      '.siu-modal-head .siu-modal-title{font-weight:600;font-size:15px;color:' + CSS_VARS.fg + ';}',
      '.siu-modal-head #siuStudioCancel{margin-left:auto;border:0;background:transparent;color:' + CSS_VARS.muted + ';font-size:18px;cursor:pointer;line-height:1;}',
      '.siu-modal-body{padding:14px 16px;display:grid;gap:12px;overflow:auto;}',
      '.siu-modal-foot{display:flex;gap:8px;justify-content:flex-end;padding:12px 16px;border-top:1px solid ' + CSS_VARS.line + ';}',
      '.siu-row{display:flex;gap:8px;align-items:flex-start;}',
      '.siu-row textarea{flex:1;}',
      '.siu-btn{border:1px solid ' + CSS_VARS.line + ';background:' + CSS_VARS.soft + ';' +
        'color:' + CSS_VARS.fg + ';border-radius:8px;padding:6px 11px;font-size:12px;cursor:pointer;}',
      '.siu-btn:hover{background:' + CSS_VARS.hover + ';}',
      '.siu-btn.primary{background:' + CSS_VARS.fg + ';color:' + CSS_VARS.bg + ';border-color:' + CSS_VARS.fg + ';}',
      '.siu-preview-block{border:1px solid ' + CSS_VARS.line + ';border-radius:12px;padding:12px;display:grid;gap:10px;}',
      '.siu-preview-name{font-weight:600;font-size:14px;color:' + CSS_VARS.fg + ';}',
      '.siu-preview-desc{font-size:12px;color:' + CSS_VARS.muted + ';}',
      '.siu-src-badge{font-size:11px;align-self:start;border:1px solid ' + CSS_VARS.line + ';border-radius:12px;padding:3px 9px;color:' + CSS_VARS.muted + ';}',
      '.siu-src-badge[data-manifest-source="model"]{color:#2f7d4f;border-color:#2f7d4f;}',
      '.siu-src-warn{font-size:11px;color:#a9552f;}',
      '.siu-table{width:100%;border-collapse:collapse;font-size:12px;}',
      '.siu-table th,.siu-table td{border-bottom:1px solid ' + CSS_VARS.line + ';padding:6px 8px;text-align:left;color:' + CSS_VARS.fg + ';}',
      '.siu-table th{color:' + CSS_VARS.muted + ';font-weight:600;}',
      '.siu-checks{display:grid;gap:6px;}',
      '.siu-check{display:flex;gap:8px;font-size:12px;color:' + CSS_VARS.fg + ';}',
      '.siu-check .ck{min-width:16px;}',
      '.siu-check.bad .ck{color:#b3402f;}',
      '.siu-check .detail{color:' + CSS_VARS.muted + ';}',
      '.siu-perms{display:flex;gap:6px;flex-wrap:wrap;}',
      '.siu-perm-chip{font-size:11px;border:1px solid ' + CSS_VARS.line + ';border-radius:12px;padding:3px 9px;color:' + CSS_VARS.muted + ';}',
      '.siu-diff{display:grid;gap:6px;}',
      '.siu-diff-row{display:flex;gap:8px;font-size:12px;color:' + CSS_VARS.fg + ';}',
      '.siu-diff-row .op{min-width:18px;font-weight:600;}',
      '.siu-diff-row.add .op{color:#2e7d32;}',
      '.siu-diff-row.remove .op{color:#b3402f;}',
      '.siu-diff-row.change .op{color:#b8860b;}',
      '.siu-version-list{display:grid;gap:8px;}',
      '.siu-version-row{display:flex;gap:10px;align-items:center;border:1px solid ' + CSS_VARS.line + ';border-radius:10px;padding:10px;}',
      '.siu-version-row .v-info{display:grid;gap:2px;flex:1;min-width:0;}',
      '.siu-version-row .v-no{font-weight:600;font-size:13px;color:' + CSS_VARS.fg + ';}',
      '.siu-version-row .v-meta{font-size:11px;color:' + CSS_VARS.muted + ';}',
      '.siu-badge{font-size:10px;border:1px solid ' + CSS_VARS.line + ';border-radius:10px;padding:2px 8px;color:' + CSS_VARS.muted + ';}',
      '.siu-empty{color:' + CSS_VARS.muted + ';font-size:12px;padding:16px;text-align:center;}',
      '.siu-error-bar{border:1px solid #b3402f;color:#b3402f;border-radius:8px;padding:8px 10px;font-size:12px;margin:0;}',
      '@media (max-width:560px){' +
        '.siu-modal-mask{padding:0;align-items:flex-end;}' +
        '.siu-modal-card{width:100%;max-height:92vh;border-radius:16px 16px 0 0;}' +
      '}'
    ].join('\n');
    var style = el('style');
    style.id = 'siu-studio-install-style';
    style.textContent = css;
    document.head.appendChild(style);
  }

  // ------------------------------------------------------------------
  // 弹窗骨架
  // ------------------------------------------------------------------
  function buildModal() {
    if (modal) return modal;
    injectStyle();

    var mask = el('div', 'siu-modal-mask');
    mask.id = 'siuStudioModal';
    mask.style.display = 'none';

    var card = el('div', 'siu-modal-card');
    var head = el('div', 'siu-modal-head');
    var title = el('span', 'siu-modal-title', '功能工坊');
    title.id = 'siuStudioTitle';
    var closeBtn = el('button', null, '×');
    closeBtn.id = 'siuStudioCancel';
    closeBtn.addEventListener('click', closeModal);
    head.appendChild(title);
    head.appendChild(closeBtn);
    card.appendChild(head);

    var body = el('div', 'siu-modal-body');

    var descRow = el('div', 'siu-row');
    var desc = el('textarea');
    desc.id = 'siuStudioDesc';
    desc.placeholder = '用一句话描述你要的功能，例如：管理论文投稿进度';
    var previewBtn = el('button', 'siu-btn', '预览');
    previewBtn.id = 'siuStudioPreviewBtn';
    previewBtn.setAttribute('data-studio-preview', '');
    descRow.appendChild(desc);
    descRow.appendChild(previewBtn);
    body.appendChild(descRow);

    var instrRow = el('div', 'siu-row');
    instrRow.hidden = true;
    var instr = el('textarea');
    instr.id = 'siuStudioInstruction';
    instr.placeholder = '输入修改指令，例如：加一个字段：标签（单选 a,b）';
    instrRow.appendChild(instr);
    body.appendChild(instrRow);

    var preview = el('div');
    preview.id = 'siuStudioPreview';
    body.appendChild(preview);

    var versions = el('div');
    versions.id = 'siuStudioVersions';
    versions.hidden = true;
    body.appendChild(versions);

    card.appendChild(body);

    var foot = el('div', 'siu-modal-foot');
    var installBtn = el('button', 'siu-btn primary', '确认安装');
    installBtn.id = 'siuStudioInstall';
    installBtn.disabled = true;
    var upgradeBtn = el('button', 'siu-btn primary', '确认升级');
    upgradeBtn.id = 'siuStudioUpgrade';
    upgradeBtn.hidden = true;
    upgradeBtn.disabled = true;
    foot.appendChild(installBtn);
    foot.appendChild(upgradeBtn);
    card.appendChild(foot);

    mask.appendChild(card);
    document.body.appendChild(mask);

    mask.addEventListener('mousedown', function (ev) {
      if (ev.target === mask) closeModal();
    });

    previewBtn.addEventListener('click', function () {
      if (pending && pending.mode === 'upgrade') { doReviseRequest(); }
      else { doPreview(); }
    });
    installBtn.addEventListener('click', doInstall);
    upgradeBtn.addEventListener('click', doUpgrade);
    instr.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' && (ev.metaKey || ev.ctrlKey)) doReviseRequest();
    });

    modal = { mask: mask, title: title, descRow: descRow, desc: desc, instrRow: instrRow, instr: instr,
      preview: preview, versions: versions, installBtn: installBtn, upgradeBtn: upgradeBtn };
    return modal;
  }

  function openModal() {
    var m = buildModal();
    m.mask.style.display = 'flex';
  }

  function closeModal() {
    if (!modal) return;
    modal.mask.style.display = 'none';
    pending = null;
    var h = deps.hooks && deps.hooks.closeModal;
    if (typeof h === 'function') h();
  }

  function resetPreview() {
    var m = modal;
    while (m.preview.firstChild) m.preview.removeChild(m.preview.firstChild);
    m.installBtn.disabled = true;
    m.upgradeBtn.disabled = true;
  }

  // ------------------------------------------------------------------
  // 预览 / diff 渲染
  // ------------------------------------------------------------------
  function renderManifestPreview(previewEl, manifest, checks, permissions, meta) {
    while (previewEl.firstChild) previewEl.removeChild(previewEl.firstChild);
    var block = el('div', 'siu-preview-block');

    block.appendChild(el('div', 'siu-preview-name', manifest.name || ''));
    var src = (meta && meta.source) || '';
    if (src) {
      var badge = el('div', 'siu-src-badge',
        src === 'model' ? '模型生成' : ('模板生成' + (meta.reason ? ' · ' + meta.reason : '')));
      badge.setAttribute('data-manifest-source', src);
      block.appendChild(badge);
      if (meta && meta.unstable) {
        var warn = el('div', 'siu-src-warn', '当前模型输出不稳定，已使用模板生成；可稍后重试或检查 Key/网络。');
        warn.setAttribute('data-model-unstable', '1');
        block.appendChild(warn);
      }
    }
    block.appendChild(el('div', 'siu-preview-desc', manifest.description || ''));

    var fields = (manifest.schema && manifest.schema.fields) || [];
    if (fields.length) {
      var table = el('table', 'siu-table');
      var thead = el('thead');
      var trh = el('tr');
      ['字段', '类型', '必填'].forEach(function (h) { trh.appendChild(el('th', null, h)); });
      thead.appendChild(trh);
      table.appendChild(thead);
      var tbody = el('tbody');
      fields.forEach(function (f) {
        var tr = el('tr');
        tr.appendChild(el('td', null, f.label || f.key));
        tr.appendChild(el('td', null, f.type || ''));
        tr.appendChild(el('td', null, f.required ? '是' : '否'));
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      block.appendChild(table);
    }

    if (checks && checks.length) {
      var checksWrap = el('div', 'siu-checks');
      checks.forEach(function (c) {
        var row = el('div', 'siu-check' + (c.ok ? '' : ' bad'));
        row.appendChild(el('span', 'ck', c.ok ? '✓' : '✗'));
        row.appendChild(el('span', null, c.name || ''));
        if (c.detail) row.appendChild(el('span', 'detail', ' · ' + c.detail));
        checksWrap.appendChild(row);
      });
      block.appendChild(checksWrap);
    }

    var perm = permissions || manifest.permissions || {};
    var chips = el('div', 'siu-perms');
    var read = perm.read || {};
    var write = perm.write || {};
    if (read.own_data) chips.appendChild(el('span', 'siu-perm-chip', '读·本地数据'));
    if (write.own_data) chips.appendChild(el('span', 'siu-perm-chip', '写·本地数据'));
    var tools = perm.tools || [];
    if (tools.length) chips.appendChild(el('span', 'siu-perm-chip', '工具：' + tools.join('、')));
    chips.appendChild(el('span', 'siu-perm-chip', '网络：' + (perm.network || 'none')));
    block.appendChild(chips);

    previewEl.appendChild(block);
  }

  function renderDiff(previewEl, diff, manifest) {
    while (previewEl.firstChild) previewEl.removeChild(previewEl);
    var block = el('div', 'siu-preview-block');
    block.appendChild(el('div', 'siu-preview-name', manifest.name || ''));

    var wrap = el('div', 'siu-diff');
    var opMap = { add: ['add', '+'], remove: ['remove', '-'], change: ['change', '~'] };
    (diff || []).forEach(function (d) {
      var kind = opMap[d.kind] || ['change', '~'];
      var row = el('div', 'siu-diff-row ' + kind[0]);
      row.appendChild(el('span', 'op', kind[1]));
      row.appendChild(el('span', null, safeText(d.label || d.path || '')));
      wrap.appendChild(row);
    });
    block.appendChild(wrap);

    var fields = (manifest.schema && manifest.schema.fields) || [];
    if (fields.length) {
      var table = el('table', 'siu-table');
      var trh = el('tr');
      ['字段', '类型', '必填'].forEach(function (h) { trh.appendChild(el('th', null, h)); });
      var thead = el('thead'); thead.appendChild(trh); table.appendChild(thead);
      var tbody = el('tbody');
      fields.forEach(function (f) {
        var tr = el('tr');
        tr.appendChild(el('td', null, f.label || f.key));
        tr.appendChild(el('td', null, f.type || ''));
        tr.appendChild(el('td', null, f.required ? '是' : '否'));
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      block.appendChild(table);
    }

    previewEl.appendChild(block);
  }

  // ------------------------------------------------------------------
  // 流程
  // ------------------------------------------------------------------
  function doPreview() {
    var m = modal;
    var description = m.desc.value.trim();
    if (!description) { toast('先写一句你要的功能'); return; }
    resetPreview();
    deps.api('/studio/preview', { method: 'POST', body: { description: description } })
      .then(function (json) {
        pending = { plan_token: json.plan_token, manifest: json.manifest, mode: 'install' };
        renderManifestPreview(m.preview, json.manifest, json.checks,
          (json.manifest && json.manifest.permissions),
          { source: json.manifest_source, reason: json.fallback_reason, unstable: json.model_unstable });
        m.installBtn.disabled = false;
      })
      .catch(function (e) {
        m.preview.appendChild(el('div', 'siu-error-bar', String((e && e.message) || '预览失败')));
      });
  }

  function doInstall() {
    if (!pending || pending.mode !== 'install') return;
    deps.api('/studio/install', { method: 'POST', body: { plan_token: pending.plan_token, manifest: pending.manifest } })
      .then(function () {
        toast('模块已安装');
        closeModal();
        if (typeof deps.hooks.onDone === 'function') deps.hooks.onDone();
      })
      .catch(function (e) { toast(String((e && e.message) || '安装失败')); });
  }

  function doReviseRequest() {
    var m = modal;
    var instruction = m.instr.value.trim();
    if (!instruction) { toast('先写修改指令'); return; }
    var moduleId = pending.moduleId;
    resetPreview();
    deps.api('/studio/modules/' + encodeURIComponent(moduleId) + '/revise', { method: 'POST', body: { instruction: instruction } })
      .then(function (json) {
        pending.plan_token = json.plan_token;
        pending.manifest = json.manifest;
        renderDiff(m.preview, json.diff, json.manifest);
        if (json.manifest_source) {
          m.preview.appendChild(el('div', 'siu-src-badge',
            json.manifest_source === 'model' ? '模型生成'
              : ('模板生成' + (json.fallback_reason ? ' · ' + json.fallback_reason : ''))));
        }
        m.upgradeBtn.disabled = false;
      })
      .catch(function (e) {
        m.preview.appendChild(el('div', 'siu-error-bar', String((e && e.message) || '修改预览失败')));
      });
  }

  // 升级 / 回滚成功后的统一收尾：清缓存 → 刷新列表并通知宿主 → 强制重渲染该 pane
  function afterMutation(moduleId) {
    if (typeof deps.hooks.invalidate === 'function') deps.hooks.invalidate(moduleId);
    var runRerender = function () {
      if (typeof deps.hooks.rerender === 'function') deps.hooks.rerender(moduleId);
    };
    if (typeof deps.hooks.onDone === 'function') {
      var r = deps.hooks.onDone();
      if (r && typeof r.then === 'function') r.then(runRerender); else runRerender();
    } else {
      runRerender();
    }
  }

  function doUpgrade() {
    if (!pending || pending.mode !== 'upgrade') return;
    var moduleId = pending.moduleId;
    deps.api('/studio/modules/' + encodeURIComponent(moduleId) + '/upgrade', {
      method: 'POST', body: { plan_token: pending.plan_token, manifest: pending.manifest }
    }).then(function () {
      toast('模块已升级');
      closeModal();
      afterMutation(moduleId);
    }).catch(function (e) { toast(String((e && e.message) || '升级失败')); });
  }

  function loadVersions(moduleId) {
    var m = modal;
    while (m.versions.firstChild) m.versions.removeChild(m.versions.firstChild);
    m.versions.appendChild(el('div', 'siu-empty', '加载中…'));

    deps.api('/studio/modules/' + encodeURIComponent(moduleId) + '/versions').then(function (json) {
      while (m.versions.firstChild) m.versions.removeChild(m.versions.firstChild);
      var items = (json && json.items) || [];
      if (!items.length) {
        m.versions.appendChild(el('div', 'siu-empty', '暂无版本记录'));
        return;
      }
      var list = el('div', 'siu-version-list');
      items.forEach(function (v) {
        var row = el('div', 'siu-version-row');
        var info = el('div', 'v-info');
        info.appendChild(el('div', 'v-no', v.version));
        info.appendChild(el('div', 'v-meta', safeText(v.created_at)));
        if (v.is_current) info.appendChild(el('span', 'siu-badge', '当前版本'));
        row.appendChild(info);

        if (!v.is_current) {
          var rb = el('button', 'siu-btn', '回滚到此版本');
          rb.setAttribute('data-studio-rollback', String(v.version));
          rb.addEventListener('click', function () { doRollback(moduleId, String(v.version)); });
          row.appendChild(rb);
        }
        list.appendChild(row);
      });
      m.versions.appendChild(list);
    }).catch(function (e) {
      while (m.versions.firstChild) m.versions.removeChild(m.versions.firstChild);
      m.versions.appendChild(el('div', 'siu-error-bar', String((e && e.message) || '版本加载失败')));
    });
  }

  function doRollback(moduleId, version) {
    deps.api('/studio/modules/' + encodeURIComponent(moduleId) + '/rollback', { method: 'POST', body: { version: version } })
      .then(function () {
        toast('已回滚到 ' + version);
        closeModal();
        afterMutation(moduleId);
      })
      .catch(function (e) { toast(String((e && e.message) || '回滚失败')); });
  }

  // ------------------------------------------------------------------
  // 对外 API
  // ------------------------------------------------------------------
  function openStudio(api, hooks) {
    deps.api = api;
    deps.hooks = hooks || {};
    var m = buildModal();
    pending = { mode: 'install' };
    m.title.textContent = '功能工坊';
    m.descRow.hidden = false;
    m.instrRow.hidden = true;
    m.preview.hidden = false;
    m.versions.hidden = true;
    m.installBtn.hidden = false;
    m.upgradeBtn.hidden = true;
    m.desc.value = '';
    resetPreview();
    openModal();
    m.desc.focus();
  }

  function revise(api, hooks, moduleId) {
    deps.api = api;
    deps.hooks = hooks || {};
    var m = buildModal();
    pending = { mode: 'upgrade', moduleId: moduleId };
    m.title.textContent = '修改模块';
    m.descRow.hidden = true;
    m.instrRow.hidden = false;
    m.preview.hidden = false;
    m.versions.hidden = true;
    m.installBtn.hidden = true;
    m.upgradeBtn.hidden = false;
    m.instr.value = '';
    resetPreview();

    deps.api('/studio/modules/' + encodeURIComponent(moduleId)).then(function (ent) {
      renderManifestPreview(m.preview, ent.manifest, [], (ent.manifest && ent.manifest.permissions));
      m.preview.appendChild(el('div', 'siu-preview-desc', '在下方输入修改指令，预览变更后再确认升级。'));
    }).catch(function () { /* 加载失败不阻塞指令输入 */ });

    openModal();
    m.instr.focus();
  }

  function showVersions(api, hooks, moduleId) {
    deps.api = api;
    deps.hooks = hooks || {};
    var m = buildModal();
    pending = { mode: 'versions', moduleId: moduleId };
    m.title.textContent = '版本与回滚';
    m.descRow.hidden = true;
    m.instrRow.hidden = true;
    m.preview.hidden = true;
    m.installBtn.hidden = true;
    m.upgradeBtn.hidden = true;
    m.versions.hidden = false;
    openModal();
    loadVersions(moduleId);
  }

  window.SIUStudioInstall = {
    VERSION: '2.3.0',
    openStudio: openStudio,
    revise: revise,
    showVersions: showVersions
  };
})();
