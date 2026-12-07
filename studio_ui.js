/*
 * SIU 2.3 Studio · 入口 / 编排层（studio_ui.js）
 * 职责：状态、fetch 封装、tab 挂载、pane 编排；优先调用
 *   window.SIUStudioRender（studio_ui/render.js）与
 *   window.SIUStudioInstall（studio_ui/install.js）；
 * 两者缺失时降级为内置实现并 console.warn，保证任意一个 js 没加载也不白屏。
 * 对外唯一全局：window.SIUStudio。IIFE 包裹，ES5 保守语法。
 * 约定：用户数据一律 textContent 赋值；禁止 innerHTML 拼数据。
 */
(function () {
  'use strict';

  // ------------------------------------------------------------------
  // 内部状态
  // ------------------------------------------------------------------
  var state = { modules: [], loaded: false, error: '' };
  var moduleCache = {}; // id -> { manifest, module, records }

  var CSS_VARS = {
    fg: 'var(--fg, #26241d)',
    bg: 'var(--bg, #fffdf8)',
    line: 'var(--line, var(--border, #e2ded3))',
    muted: 'var(--muted, #8b877d)',
    soft: 'var(--surface-soft, #faf8f2)',
    hover: 'var(--surface-hover, #eae7de)'
  };

  // ------------------------------------------------------------------
  // 小工具
  // ------------------------------------------------------------------
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function escKey(k) {
    return String(k).replace(/[^a-zA-Z0-9_-]/g, '');
  }

  function safeText(v) {
    if (v === null || v === undefined) return '';
    if (typeof v === 'boolean') return v ? '是' : '否';
    return String(v);
  }

  function boardOf(module) {
    return module && module.board === 'life' ? 'life' : 'work';
  }

  function callHook(fn, args) {
    if (typeof fn === 'function') {
      try { fn.apply(null, args || []); } catch (e) { /* 宿主钩子异常不影响本线 */ }
    }
  }

  function toast(msg) {
    if (typeof window.toast === 'function') { window.toast(msg); return; }
    var box = el('div', 'siu-toast', msg);
    box.style.cssText = 'position:fixed;left:50%;bottom:48px;transform:translateX(-50%);' +
      'background:' + CSS_VARS.soft + ';color:' + CSS_VARS.fg + ';' +
      'border:1px solid ' + CSS_VARS.line + ';border-radius:10px;padding:9px 14px;' +
      'font-size:13px;z-index:10000;max-width:80%;text-align:center;';
    document.body.appendChild(box);
    setTimeout(function () { if (box.parentNode) box.parentNode.removeChild(box); }, 2200);
  }

  // ------------------------------------------------------------------
  // api 封装：同源 fetch；非 2xx 抛 Error(json.error)
  // ------------------------------------------------------------------
  function api(path, opts) {
    opts = opts || {};
    var init = {
      method: opts.method || 'GET',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin'
    };
    if (opts.body !== undefined && opts.body !== null) {
      init.body = JSON.stringify(opts.body);
    }
    return fetch(path, init).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (json) {
        if (!res.ok) {
          var msg = (json && json.error) || ('HTTP ' + res.status);
          var err = new Error(msg);
          err.code = (json && json.code) || '';
          err.fieldErrors = (json && json.field_errors) || null;
          throw err;
        }
        return json;
      });
    });
  }

  function refresh() {
    return api('/studio/modules').then(function (json) {
      state.modules = (json && json.items) || [];
      state.loaded = true;
      state.error = '';
      return state.modules;
    }).catch(function (e) {
      state.error = String((e && e.message) || e);
      state.loaded = false;
      throw e;
    });
  }

  function modulesForBoard(board) {
    var out = [];
    for (var i = 0; i < state.modules.length; i++) {
      var m = state.modules[i];
      if (!m || !m.name) continue;
      if (m.active === false) continue;
      if (boardOf(m) !== board) continue;
      out.push(m);
    }
    return out;
  }

  function listPaneKeys(board) {
    return modulesForBoard(board).map(function (m) { return 'st-' + m.id; });
  }

  function loadModule(id) {
    var cached = moduleCache[id];
    if (cached && cached.manifest) return Promise.resolve(cached);
    return api('/studio/modules/' + encodeURIComponent(id)).then(function (json) {
      var entry = moduleCache[id] || {};
      entry.manifest = json.manifest;
      entry.module = json.module;
      moduleCache[id] = entry;
      return entry;
    });
  }

  function loadRecords(id) {
    return api('/studio/modules/' + encodeURIComponent(id) + '/records?limit=50&offset=0&q=').then(function (json) {
      var entry = moduleCache[id] || (moduleCache[id] = {});
      entry.records = { items: (json && json.items) || [], total: (json && json.total) || 0 };
      return entry.records;
    });
  }

  // ------------------------------------------------------------------
  // 样式注入（pane 相关；弹窗样式由 install.js 注入）
  // ------------------------------------------------------------------
  function injectStyle() {
    if (document.getElementById('siu-studio-style')) return;
    var css = [
      '.siu-mod-pane{margin:0 0 18px;}',
      '.siu-pane-head{display:flex;align-items:center;gap:8px;margin:0 0 12px;flex-wrap:wrap;}',
      '.siu-pane-title{font-weight:600;font-size:15px;color:' + CSS_VARS.fg + ';}',
      '.siu-pane-sub{color:' + CSS_VARS.muted + ';font-size:11px;}',
      '.siu-pane-actions{margin-left:auto;display:flex;gap:6px;}',
      '.siu-btn{border:1px solid ' + CSS_VARS.line + ';background:' + CSS_VARS.soft + ';' +
        'color:' + CSS_VARS.fg + ';border-radius:8px;padding:6px 11px;font-size:12px;cursor:pointer;}',
      '.siu-btn:hover{background:' + CSS_VARS.hover + ';}',
      '.siu-btn.primary{background:' + CSS_VARS.fg + ';color:' + CSS_VARS.bg + ';border-color:' + CSS_VARS.fg + ';}',
      '.siu-btn.danger{color:#b3402f;}',
      '.siu-section{font-size:11px;letter-spacing:1.2px;text-transform:uppercase;color:' + CSS_VARS.muted + ';margin:16px 0 8px;}',
      '.siu-form{display:grid;gap:10px;}',
      '.siu-field{display:grid;gap:4px;}',
      '.siu-field label{font-size:12px;color:' + CSS_VARS.fg + ';}',
      '.siu-field .req{color:#b3402f;margin-left:2px;}',
      '.siu-field input,.siu-field select,.siu-field textarea{background:' + CSS_VARS.bg + ';' +
        'border:1px solid ' + CSS_VARS.line + ';color:' + CSS_VARS.fg + ';border-radius:8px;' +
        'padding:8px;font:inherit;width:100%;box-sizing:border-box;}',
      '.siu-field textarea{min-height:64px;resize:vertical;}',
      '.siu-field-error{color:#b3402f;font-size:11px;}',
      '.siu-error-bar{border:1px solid #b3402f;color:#b3402f;border-radius:8px;padding:8px 10px;font-size:12px;margin:0 0 10px;}',
      '.siu-list{display:grid;gap:8px;}',
      '.studio-record{display:flex;gap:10px;align-items:flex-start;border:1px solid ' + CSS_VARS.line + ';' +
        'border-radius:10px;padding:10px;background:' + CSS_VARS.bg + ';}',
      '.studio-record .rec-body{display:grid;gap:3px;flex:1;min-width:0;}',
      '.studio-record .rec-row{font-size:13px;color:' + CSS_VARS.fg + ';word-break:break-word;}',
      '.studio-record .rec-row small{color:' + CSS_VARS.muted + ';margin-right:5px;}',
      '.studio-record .rec-del{flex:0 0 auto;}',
      '.siu-empty{color:' + CSS_VARS.muted + ';font-size:12px;padding:16px;text-align:center;}',
      '.siu-card-grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));}',
      '.siu-card{border:1px solid ' + CSS_VARS.line + ';border-radius:12px;padding:12px;background:' + CSS_VARS.bg + ';display:grid;gap:5px;}',
      '.siu-card .card-title{font-weight:600;font-size:13px;color:' + CSS_VARS.fg + ';}',
      '.siu-card .card-row{font-size:12px;color:' + CSS_VARS.muted + ';word-break:break-word;}',
      '.siu-detail{border:1px solid ' + CSS_VARS.line + ';border-radius:12px;padding:14px;display:grid;gap:8px;}',
      '.siu-detail .detail-row{display:flex;gap:8px;font-size:13px;}',
      '.siu-detail .detail-row small{color:' + CSS_VARS.muted + ';min-width:74px;}',
      '.siu-timeline{display:grid;gap:10px;}',
      '.siu-tl-item{display:flex;gap:10px;border-left:2px solid ' + CSS_VARS.line + ';padding:2px 0 2px 12px;}',
      '.siu-tl-time{color:' + CSS_VARS.muted + ';font-size:11px;min-width:86px;}',
      '.siu-tl-body{font-size:13px;color:' + CSS_VARS.fg + ';word-break:break-word;}',
      '.siu-chart-ph{border:1px dashed ' + CSS_VARS.line + ';border-radius:12px;padding:22px;text-align:center;color:' + CSS_VARS.muted + ';font-size:12px;}',
      '.siu-chart-ph .ph-title{color:' + CSS_VARS.fg + ';font-size:13px;margin-bottom:5px;}'
    ].join('\n');
    var style = el('style');
    style.id = 'siu-studio-style';
    style.textContent = css;
    document.head.appendChild(style);
  }

  // ------------------------------------------------------------------
  // 适配器选择：优先子模块，缺失则内置降级并 warn
  // ------------------------------------------------------------------
  var renderWarned = false;
  var installWarned = false;

  // —— 内置降级渲染（子模块缺失时兜底；只覆盖最小可用路径）——
  function builtinFieldControl(field) {
    var f = field || {};
    var t = f.type || 'text';
    var ctrl;
    if (t === 'bool') { ctrl = document.createElement('input'); ctrl.type = 'checkbox'; ctrl.checked = !!f.default; }
    else if (t === 'enum') {
      ctrl = document.createElement('select');
      (f.options || []).forEach(function (opt) { var o = el('option', null, opt); o.value = opt; ctrl.appendChild(o); });
    } else if (t === 'long_text') { ctrl = document.createElement('textarea'); ctrl.value = safeText(f.default); }
    else {
      ctrl = document.createElement('input');
      ctrl.type = (t === 'number') ? 'number' : (t === 'date') ? 'date' : (t === 'time') ? 'time' : 'text';
      ctrl.value = safeText(f.default);
    }
    ctrl.setAttribute('data-studio-field', escKey(f.key || ''));
    return ctrl;
  }

  function builtinFormatValue(field, value) { return safeText(value); }

  function builtinRenderLayout(manifest, records, opts) {
    opts = opts || {};
    records = records || [];
    var frag = document.createDocumentFragment();
    var controls = {};
    var comps = (manifest && manifest.layout && manifest.layout.components) || [];
    comps.forEach(function (comp) {
      if (comp.type === 'section') {
        frag.appendChild(el('div', 'siu-section', comp.title || ''));
      } else if (comp.type === 'form') {
        var rows = (comp.fields || []).map(function (k) {
          var f = fieldByKeyLocal(manifest, k);
          return { key: k, label: f ? f.label : k, field: f || { key: k, label: k, type: 'text' } };
        });
        var form = el('form', 'siu-form');
        rows.forEach(function (r) {
          var wrap = el('div', 'siu-field');
          var label = el('label');
          label.appendChild(el('span', null, r.label));
          if (r.field.required) label.appendChild(el('span', 'req', '*'));
          wrap.appendChild(label);
          var ctrl = builtinFieldControl(r.field);
          wrap.appendChild(ctrl);
          var errNode = el('div', 'siu-field-error');
          errNode.hidden = true;
          wrap.appendChild(errNode);
          controls[r.key] = { ctrl: ctrl, err: errNode, field: r.field };
          form.appendChild(wrap);
        });
        var submit = el('button', 'siu-btn primary', comp.submit_label || '保存');
        submit.setAttribute('type', 'submit');
        submit.setAttribute('data-studio-submit', '');
        form.appendChild(submit);
        form.addEventListener('submit', function (ev) {
          ev.preventDefault();
          if (typeof opts.onSubmit === 'function') opts.onSubmit(readDataLocal(controls));
        });
        frag.appendChild(form);
      } else if (comp.type === 'list') {
        var wrap = el('div', 'siu-list');
        wrap.setAttribute('data-studio-records', '');
        if (!records.length) {
          wrap.appendChild(el('div', 'siu-empty', comp.empty_text || '还没有记录'));
        } else {
          records.forEach(function (rec) {
            var row = el('div', 'studio-record');
            var body = el('div', 'rec-body');
            (comp.fields || []).forEach(function (k) {
              var f = fieldByKeyLocal(manifest, k);
              var line = el('div', 'rec-row');
              line.appendChild(el('small', null, f ? f.label : k));
              line.appendChild(el('span', null, safeText((rec.data || {})[k])));
              body.appendChild(line);
            });
            row.appendChild(body);
            var del = el('button', 'siu-btn danger rec-del', '删除');
            del.setAttribute('data-studio-delete', String(rec.rid));
            del.addEventListener('click', function () { if (typeof opts.onDelete === 'function') opts.onDelete(rec.rid); });
            row.appendChild(del);
            wrap.appendChild(row);
          });
        }
        frag.appendChild(wrap);
      }
    });
    frag.controller = {
      readData: function () { return readDataLocal(controls); },
      setFieldErrors: function () {},
      clearErrors: function () {}
    };
    return frag;
  }

  function fieldByKeyLocal(manifest, key) {
    var fields = (manifest && manifest.schema && manifest.schema.fields) || [];
    for (var i = 0; i < fields.length; i++) { if (fields[i].key === key) return fields[i]; }
    return null;
  }

  function readDataLocal(controls) {
    var data = {};
    Object.keys(controls).forEach(function (k) {
      var c = controls[k];
      if (c.field.type === 'bool') data[k] = !!c.ctrl.checked;
      else if (c.field.type === 'number') {
        var v = c.ctrl.value.trim();
        data[k] = v === '' ? '' : Number(v);
      } else data[k] = c.ctrl.value;
    });
    return data;
  }

  var builtinRender = {
    VERSION: '2.3.0',
    fieldControl: builtinFieldControl,
    formatValue: builtinFormatValue,
    renderLayout: builtinRenderLayout
  };

  // —— 内置降级弹窗（子模块缺失时兜底；保证弹窗能开、钩子 id 在位）——
  var fbModal = null;
  function builtinEnsureModal() {
    if (fbModal) return fbModal;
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
    closeBtn.addEventListener('click', function () { mask.style.display = 'none'; });
    head.appendChild(title); head.appendChild(closeBtn); card.appendChild(head);
    var body = el('div', 'siu-modal-body');
    var descRow = el('div', 'siu-row');
    var desc = el('textarea'); desc.id = 'siuStudioDesc';
    var previewBtn = el('button', 'siu-btn', '预览');
    previewBtn.id = 'siuStudioPreviewBtn';
    previewBtn.setAttribute('data-studio-preview', '');
    descRow.appendChild(desc); descRow.appendChild(previewBtn); body.appendChild(descRow);
    var instrRow = el('div', 'siu-row'); instrRow.hidden = true;
    var instr = el('textarea'); instr.id = 'siuStudioInstruction'; instrRow.appendChild(instr); body.appendChild(instrRow);
    var preview = el('div'); preview.id = 'siuStudioPreview'; body.appendChild(preview);
    var versions = el('div'); versions.id = 'siuStudioVersions'; versions.hidden = true; body.appendChild(versions);
    card.appendChild(body);
    var foot = el('div', 'siu-modal-foot');
    var installBtn = el('button', 'siu-btn primary', '确认安装'); installBtn.id = 'siuStudioInstall';
    var upgradeBtn = el('button', 'siu-btn primary', '确认升级'); upgradeBtn.id = 'siuStudioUpgrade';
    foot.appendChild(installBtn); foot.appendChild(upgradeBtn); card.appendChild(foot);
    mask.appendChild(card); document.body.appendChild(mask);
    fbModal = { mask: mask, desc: desc, instr: instr, preview: preview, versions: versions };
    return fbModal;
  }

  var builtinInstall = {
    VERSION: '2.3.0',
    openStudio: function () {
      var m = builtinEnsureModal();
      m.mask.style.display = 'flex';
      m.desc.value = '';
      setTimeout(function () { m.desc.focus(); }, 0);
    },
    revise: function (api, hooks, moduleId) {
      var m = builtinEnsureModal();
      m.mask.style.display = 'flex';
      m.preview.textContent = '修改流程需加载 install.js 完整版（降级模式仅占位）。';
    },
    showVersions: function (api, hooks, moduleId) {
      var m = builtinEnsureModal();
      m.mask.style.display = 'flex';
      m.versions.textContent = '版本流程需加载 install.js 完整版（降级模式仅占位）。';
    }
  };

  function getRender() {
    if (window.SIUStudioRender) return window.SIUStudioRender;
    if (!renderWarned) { console.warn('[SIU] render.js 未加载，使用内置降级渲染'); renderWarned = true; }
    return builtinRender;
  }

  function getInstall() {
    if (window.SIUStudioInstall) return window.SIUStudioInstall;
    if (!installWarned) { console.warn('[SIU] install.js 未加载，使用内置降级弹窗'); installWarned = true; }
    return builtinInstall;
  }

  // ------------------------------------------------------------------
  // pane 渲染编排
  // ------------------------------------------------------------------
  function rerenderPaneBody(paneEl, moduleId) {
    if (!paneEl) return;
    var body = paneEl.querySelector('.siu-pane-body');
    if (!body) return;
    while (body.firstChild) body.removeChild(body.firstChild);
    var entry = moduleCache[moduleId];
    if (entry && entry.manifest) {
      attachLayout(body, entry.manifest, entry.records ? entry.records.items : [], moduleId);
    }
  }

  function attachLayout(body, manifest, records, moduleId) {
    var render = getRender();
    var frag = render.renderLayout(manifest, records, {
      onSubmit: function (data) { submitRecord(moduleId, data, body); },
      onDelete: function (rid) { deleteRecord(moduleId, rid); }
    });
    body._controller = frag.controller;
    body.appendChild(frag);
  }

  function submitRecord(moduleId, data, body) {
    api('/studio/modules/' + encodeURIComponent(moduleId) + '/records', { method: 'POST', body: { data: data } })
      .then(function () {
        return loadRecords(moduleId).then(function () {
          rerenderPaneBody(body.closest('.siu-mod-pane'), moduleId);
        });
      })
      .catch(function (e) {
        var pane = body.closest('.siu-mod-pane');
        var errorBar = pane && pane.querySelector('.siu-error-bar');
        if (errorBar) {
          errorBar.hidden = false;
          errorBar.textContent = String((e && e.message) || '提交失败');
        }
        if (body._controller && e && e.fieldErrors) body._controller.setFieldErrors(e.fieldErrors);
      });
  }

  function deleteRecord(moduleId, rid) {
    if (!window.confirm('确认删除这条记录？')) return;
    api('/studio/modules/' + encodeURIComponent(moduleId) + '/records/' + encodeURIComponent(rid) + '/delete', { method: 'POST' })
      .then(function () {
        return loadRecords(moduleId).then(function () {
          var pane = document.querySelector('.siu-mod-pane[data-studio-id="' + escKey(moduleId) + '"]');
          if (pane) rerenderPaneBody(pane, moduleId);
        });
      })
      .catch(function (e) { toast(String((e && e.message) || '删除失败')); });
  }

  function renderPane(paneEl, moduleId) {
    if (!paneEl) return;
    // 根节点由宿主创建并已带 id/class/data-studio-id/data-studio-board，
    // 这里只向传入的 el 内渲染内容，不新建根节点、不改宿主属性。
    injectStyle();
    var entry = moduleCache[moduleId];

    while (paneEl.firstChild) paneEl.removeChild(paneEl.firstChild);
    var head = el('div', 'siu-pane-head');
    var title = el('span', 'siu-pane-title', (entry && entry.manifest && entry.manifest.name) || moduleId);
    head.appendChild(title);
    if (entry && entry.manifest) {
      head.appendChild(el('span', 'siu-pane-sub', 'v' + entry.manifest.version));
    }
    var actions = el('div', 'siu-pane-actions');
    var reviseBtn = el('button', 'siu-btn', '修改');
    reviseBtn.addEventListener('click', function () { SIUStudio.revise(moduleId); });
    var verBtn = el('button', 'siu-btn', '版本');
    verBtn.addEventListener('click', function () { SIUStudio.showVersions(moduleId); });
    var toggleBtn = el('button', 'siu-btn', '停用');
    toggleBtn.addEventListener('click', function () {
      var ent = moduleCache[moduleId];
      var nextActive = !(ent && ent.module && ent.module.active !== false);
      api('/studio/modules/' + encodeURIComponent(moduleId) + '/toggle', { method: 'POST', body: { active: nextActive } })
        .then(function () { return refresh().then(function () { ensurePanes(); }); })
        .catch(function (e) { toast(String((e && e.message) || '操作失败')); });
    });
    actions.appendChild(reviseBtn);
    actions.appendChild(verBtn);
    actions.appendChild(toggleBtn);
    head.appendChild(actions);
    paneEl.appendChild(head);

    var errorBar = el('div', 'siu-error-bar');
    errorBar.hidden = true;
    paneEl.appendChild(errorBar);

    var body = el('div', 'siu-pane-body');
    paneEl.appendChild(body);

    loadModule(moduleId).then(function (ent) {
      title.textContent = ent.manifest.name || moduleId;
      if (ent.module && ent.module.active === false) toggleBtn.textContent = '启用';
      return loadRecords(moduleId).catch(function () { return { items: [], total: 0 }; }).then(function () {
        attachLayout(body, ent.manifest, ent.records ? ent.records.items : [], moduleId);
      });
    }).catch(function (e) {
      errorBar.hidden = false;
      errorBar.textContent = String((e && e.message) || '加载模块失败');
    });
  }

  function ensurePanes() {
    var roots = {
      work: document.querySelector('#view-work .page-inner'),
      life: document.querySelector('#view-life .page-inner')
    };
    ['work', 'life'].forEach(function (board) {
      var root = roots[board];
      if (!root) return;
      modulesForBoard(board).forEach(function (m) {
        var paneId = (board === 'life' ? 'siuLPane-st-' : 'siuWPane-st-') + m.id;
        var pane = document.getElementById(paneId);
        if (pane) return; // 宿主已创建，幂等跳过，不重复建、不重建
        pane = el('div', 'siu-mod-pane');
        pane.id = paneId;
        pane.setAttribute('data-studio-id', m.id);
        pane.setAttribute('data-studio-board', board);
        root.appendChild(pane);
        renderPane(pane, m.id);
      });
    });
  }

  // 安装/升级/回滚成功后的统一收尾：先刷新拿最新列表，再通知宿主重渲染 tab
  function postRefresh() {
    return refresh().then(function () {
      ensurePanes();
      callHook(SIUStudio.onModulesChanged);
    });
  }

  // 清掉某模块的本地缓存（升级/回滚后强制下次拉新 manifest）
  function invalidateModule(moduleId) {
    delete moduleCache[moduleId];
  }

  // 清缓存并强制重渲染该模块 pane（宿主只重建 tab 栏，不会重新 activateModPane）
  function rerenderModule(moduleId) {
    invalidateModule(moduleId);
    var pane = document.querySelector('.siu-mod-pane[data-studio-id="' + escKey(moduleId) + '"]');
    if (pane) renderPane(pane, moduleId);
  }

  // ------------------------------------------------------------------
  // 对外导出（唯一全局）
  // ------------------------------------------------------------------
  var SIUStudio = {
    VERSION: '2.3.0',
    state: state,
    api: api,
    refresh: refresh,
    modulesForBoard: modulesForBoard,
    listPaneKeys: listPaneKeys,
    ensurePanes: ensurePanes,
    renderPane: renderPane,
    openStudio: function () {
      getInstall().openStudio(api, {
        onDone: postRefresh, toast: toast, closeModal: function () {},
        invalidate: invalidateModule, rerender: rerenderModule
      });
    },
    revise: function (moduleId) {
      getInstall().revise(api, {
        onDone: postRefresh, toast: toast,
        invalidate: invalidateModule, rerender: rerenderModule
      }, moduleId);
    },
    showVersions: function (moduleId) {
      getInstall().showVersions(api, {
        onDone: postRefresh, toast: toast,
        invalidate: invalidateModule, rerender: rerenderModule
      }, moduleId);
    },
    onModulesChanged: null
  };

  window.SIUStudio = SIUStudio;
})();
