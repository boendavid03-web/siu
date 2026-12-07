/*
 * SIU 2.3 Studio · 前端渲染器（C 线）
 * 单文件、无构建、无外部依赖；只挂一个全局 window.SIUStudio。
 * 契约基准：siu_studio/CONTRACT.md §3 / §4 / §4.1。
 * 约定：用户数据（manifest / 记录 / 接口文案）一律 textContent 赋值，
 *       结构骨架允许 createElement 拼接，禁止 innerHTML 拼数据。
 */
(function () {
  'use strict';

  // ------------------------------------------------------------------
  // 内部状态
  // ------------------------------------------------------------------
  var state = { modules: [], loaded: false, error: '' };
  var moduleCache = {}; // id -> { manifest, module, records }
  var modal = null;     // 弹窗懒创建
  var pending = null;   // { plan_token, manifest, mode: 'install'|'upgrade', moduleId }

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
    // 字段 key 契约白名单 [a-z0-9_]，这里仅做兜底
    return String(k).replace(/[^a-zA-Z0-9_-]/g, '');
  }

  function fieldByKey(manifest, key) {
    var fields = (manifest && manifest.schema && manifest.schema.fields) || [];
    for (var i = 0; i < fields.length; i++) {
      if (fields[i].key === key) return fields[i];
    }
    return null;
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
    // 自带轻量 toast（宿主没有 toast 时兜底）
    var box = el('div', 'siu-toast', msg);
    box.style.cssText = 'position:fixed;left:50%;bottom:48px;transform:translateX(-50%);' +
      'background:' + CSS_VARS.soft + ';color:' + CSS_VARS.fg + ';' +
      'border:1px solid ' + CSS_VARS.line + ';border-radius:10px;padding:9px 14px;' +
      'font-size:13px;z-index:10000;max-width:80%;text-align:center;';
    document.body.appendChild(box);
    setTimeout(function () {
      if (box.parentNode) box.parentNode.removeChild(box);
    }, 2200);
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
  // 样式注入（只注入一次；全部走宿主 CSS 变量 + 兜底色）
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
      '.siu-empty{color:' + CSS_VARS.muted + ';font-size:12px;padding:16px;text-align:center;}' ,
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
      '.siu-chart-ph .ph-title{color:' + CSS_VARS.fg + ';font-size:13px;margin-bottom:5px;}',
      // 弹窗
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
      '.siu-preview-block{border:1px solid ' + CSS_VARS.line + ';border-radius:12px;padding:12px;display:grid;gap:10px;}',
      '.siu-preview-name{font-weight:600;font-size:14px;color:' + CSS_VARS.fg + ';}',
      '.siu-preview-desc{font-size:12px;color:' + CSS_VARS.muted + ';}',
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
      '@media (max-width:560px){' +
        '.siu-modal-mask{padding:0;align-items:flex-end;}' +
        '.siu-modal-card{width:100%;max-height:92vh;border-radius:16px 16px 0 0;}' +
      '}'
    ].join('\n');
    var style = el('style');
    style.id = 'siu-studio-style';
    style.textContent = css; // 样式字符串是静态骨架，不含用户数据
    document.head.appendChild(style);
  }

  // ------------------------------------------------------------------
  // 组件渲染
  // ------------------------------------------------------------------
  function resolveFields(manifest, comp) {
    var keys = comp.fields || [];
    return keys.map(function (k) {
      var f = fieldByKey(manifest, k);
      return { key: k, label: f ? f.label : k, field: f };
    });
  }

  function renderForm(container, manifest, comp, moduleId, paneErrorBar) {
    var rows = resolveFields(manifest, comp);
    var form = el('form', 'siu-form');
    var controls = {};

    rows.forEach(function (r) {
      var f = r.field || { key: r.key, label: r.label, type: 'text', required: false, options: [], default: '' };
      var wrap = el('div', 'siu-field');
      var label = el('label');
      var labelText = el('span', null, r.label);
      label.appendChild(labelText);
      if (f.required) {
        var star = el('span', 'req', '*');
        label.appendChild(star);
      }
      wrap.appendChild(label);

      var ctrl;
      var t = f.type || 'text';
      if (t === 'bool') {
        ctrl = document.createElement('input');
        ctrl.type = 'checkbox';
        ctrl.checked = !!f.default;
      } else if (t === 'enum') {
        ctrl = document.createElement('select');
        var opts = f.options || [];
        opts.forEach(function (opt) {
          var o = el('option', null, opt);
          o.value = opt;
          ctrl.appendChild(o);
        });
        if (f.default !== undefined && f.default !== null) ctrl.value = String(f.default);
      } else if (t === 'long_text') {
        ctrl = document.createElement('textarea');
        ctrl.value = safeText(f.default);
      } else {
        ctrl = document.createElement('input');
        ctrl.type = (t === 'number') ? 'number' : (t === 'date') ? 'date' : (t === 'time') ? 'time' : 'text';
        ctrl.value = safeText(f.default);
        if (t === 'number') { ctrl.step = 'any'; }
      }
      ctrl.setAttribute('data-studio-field', escKey(r.key));
      ctrl.dataset.studioField = r.key;
      wrap.appendChild(ctrl);

      var errNode = el('div', 'siu-field-error');
      errNode.hidden = true;
      wrap.appendChild(errNode);

      controls[r.key] = { ctrl: ctrl, err: errNode, field: f };
      form.appendChild(wrap);
    });

    var submit = el('button', 'siu-btn primary', comp.submit_label || '提交');
    submit.setAttribute('type', 'submit');
    submit.setAttribute('data-studio-submit', '');
    form.appendChild(submit);

    function clearFieldErrors() {
      Object.keys(controls).forEach(function (k) {
        controls[k].err.hidden = true;
        controls[k].err.textContent = '';
      });
      if (paneErrorBar) { paneErrorBar.hidden = true; paneErrorBar.textContent = ''; }
    }

    function readData() {
      var data = {};
      rows.forEach(function (r) {
        var c = controls[r.key];
        if (!c) return;
        var f = c.field;
        if (f.type === 'bool') {
          data[r.key] = !!c.ctrl.checked;
        } else if (f.type === 'number') {
          var v = c.ctrl.value.trim();
          if (v === '') { if (f.required) data[r.key] = ''; }
          else data[r.key] = Number(v);
        } else {
          data[r.key] = c.ctrl.value;
        }
      });
      return data;
    }

    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      clearFieldErrors();
      var data = readData();
      api('/studio/modules/' + encodeURIComponent(moduleId) + '/records', { method: 'POST', body: { data: data } })
        .then(function () {
          // 成功：清空表单并刷新列表
          rows.forEach(function (r) {
            var c = controls[r.key];
            if (!c) return;
            if (c.field.type === 'bool') c.ctrl.checked = !!c.field.default;
            else c.ctrl.value = safeText(c.field.default);
          });
          return loadRecords(moduleId).then(function () {
            rerenderPaneBody(container.closest('.siu-mod-pane'), moduleId);
          });
        })
        .catch(function (e) {
          if (paneErrorBar) {
            paneErrorBar.hidden = false;
            paneErrorBar.textContent = String((e && e.message) || '提交失败');
          }
          var fe = e && e.fieldErrors;
          if (fe) {
            Object.keys(fe).forEach(function (k) {
              var c = controls[k];
              if (c) { c.err.textContent = safeText(fe[k]); c.err.hidden = false; }
            });
          }
        });
    });

    container.appendChild(form);
  }

  function renderList(container, manifest, comp, moduleId) {
    var rows = resolveFields(manifest, comp);
    var wrap = el('div', 'siu-list');
    wrap.setAttribute('data-studio-records', '');

    var records = (moduleCache[moduleId] && moduleCache[moduleId].records &&
      moduleCache[moduleId].records.items) || [];

    if (!records.length) {
      wrap.appendChild(el('div', 'siu-empty', comp.empty_text || '暂无记录'));
      container.appendChild(wrap);
      return;
    }

    records.forEach(function (rec) {
      var row = el('div', 'studio-record');
      var body = el('div', 'rec-body');
      rows.forEach(function (r) {
        var data = rec.data || {};
        var line = el('div', 'rec-row');
        var lab = el('small', null, r.label);
        var val = el('span', null, safeText(data[r.key]));
        line.appendChild(lab);
        line.appendChild(val);
        body.appendChild(line);
      });
      row.appendChild(body);

      var del = el('button', 'siu-btn danger rec-del', '删除');
      del.addEventListener('click', function () {
        if (!window.confirm('确认删除这条记录？')) return;
        api('/studio/modules/' + encodeURIComponent(moduleId) + '/records/' + encodeURIComponent(rec.rid) + '/delete', { method: 'POST' })
          .then(function () {
            return loadRecords(moduleId).then(function () {
              rerenderPaneBody(container.closest('.siu-mod-pane'), moduleId);
            });
          })
          .catch(function (e) { toast(String((e && e.message) || '删除失败')); });
      });
      row.appendChild(del);
      wrap.appendChild(row);
    });

    container.appendChild(wrap);
  }

  function renderCards(container, manifest, comp) {
    var rows = resolveFields(manifest, comp);
    var records = (moduleCache[comp._moduleId] && moduleCache[comp._moduleId].records &&
      moduleCache[comp._moduleId].records.items) || [];
    var grid = el('div', 'siu-card-grid');
    if (!records.length) {
      grid.appendChild(el('div', 'siu-empty', comp.empty_text || '暂无记录'));
      container.appendChild(grid);
      return;
    }
    records.forEach(function (rec) {
      var card = el('div', 'siu-card');
      var first = rows[0];
      if (first) {
        card.appendChild(el('div', 'card-title', safeText((rec.data || {})[first.key])));
      }
      rows.forEach(function (r) {
        if (first && r.key === first.key) return;
        var line = el('div', 'card-row');
        line.appendChild(el('span', null, r.label + '：'));
        line.appendChild(el('span', null, safeText((rec.data || {})[r.key])));
        card.appendChild(line);
      });
      grid.appendChild(card);
    });
    container.appendChild(grid);
  }

  function renderDetail(container, manifest, comp) {
    var rows = resolveFields(manifest, comp);
    var records = (moduleCache[comp._moduleId] && moduleCache[comp._moduleId].records &&
      moduleCache[comp._moduleId].records.items) || [];
    if (!records.length) {
      container.appendChild(el('div', 'siu-empty', comp.empty_text || '暂无记录'));
      return;
    }
    var detail = el('div', 'siu-detail');
    var rec = records[0];
    rows.forEach(function (r) {
      var line = el('div', 'detail-row');
      line.appendChild(el('small', null, r.label));
      line.appendChild(el('span', null, safeText((rec.data || {})[r.key])));
      detail.appendChild(line);
    });
    container.appendChild(detail);
  }

  function renderTimeline(container, manifest, comp) {
    var records = (moduleCache[comp._moduleId] && moduleCache[comp._moduleId].records &&
      moduleCache[comp._moduleId].records.items) || [];
    var wrap = el('div', 'siu-timeline');
    if (!records.length) {
      wrap.appendChild(el('div', 'siu-empty', comp.empty_text || '暂无记录'));
      container.appendChild(wrap);
      return;
    }
    var dateField = comp.date_field || (comp.fields && comp.fields[0]) || null;
    records.forEach(function (rec) {
      var item = el('div', 'siu-tl-item');
      var when = dateField ? safeText((rec.data || {})[dateField]) : safeText(rec.created_at);
      item.appendChild(el('div', 'siu-tl-time', when));
      var body = el('div', 'siu-tl-body');
      var fields = resolveFields(manifest, comp);
      fields.forEach(function (r) {
        var line = el('div', null);
        line.appendChild(el('span', null, r.label + '：'));
        line.appendChild(el('span', null, safeText((rec.data || {})[r.key])));
        body.appendChild(line);
      });
      item.appendChild(body);
      wrap.appendChild(item);
    });
    container.appendChild(wrap);
  }

  function renderChartPlaceholder(container, manifest, comp) {
    var box = el('div', 'siu-chart-ph');
    box.appendChild(el('div', 'ph-title', comp.title || '图表占位'));
    var fields = (comp.fields || []).join('、');
    box.appendChild(el('div', null, '绑定字段：' + (fields || '（未指定）')));
    container.appendChild(box);
  }

  function renderComponents(body, manifest, moduleId) {
    var comps = (manifest.layout && manifest.layout.components) || [];
    comps.forEach(function (comp) {
      comp._moduleId = moduleId;
      switch (comp.type) {
        case 'section':
          body.appendChild(el('div', 'siu-section', comp.title || ''));
          break;
        case 'form':
          renderForm(body, manifest, comp, moduleId, body._errorBar);
          break;
        case 'list':
          renderList(body, manifest, comp, moduleId);
          break;
        case 'card':
          renderCards(body, manifest, comp);
          break;
        case 'detail':
          renderDetail(body, manifest, comp);
          break;
        case 'timeline':
          renderTimeline(body, manifest, comp);
          break;
        case 'chart_placeholder':
          renderChartPlaceholder(body, manifest, comp);
          break;
        default:
          // 未知组件类型静默跳过，不崩页面
          break;
      }
    });
  }

  function rerenderPaneBody(paneEl, moduleId) {
    if (!paneEl) return;
    var body = paneEl.querySelector('.siu-pane-body');
    if (!body) return;
    while (body.firstChild) body.removeChild(body.firstChild);
    var entry = moduleCache[moduleId];
    if (entry && entry.manifest) renderComponents(body, entry.manifest, moduleId);
  }

  function renderPane(paneEl, moduleId) {
    if (!paneEl) return;
    // 根节点由宿主创建并已带 id/class/data-studio-id/data-studio-board，
    // 这里只向传入的 el 内渲染内容，不新建根节点、不改宿主属性。
    var entry = moduleCache[moduleId];

    // 头部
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
        .then(function () {
          return refresh().then(function () { ensurePanes(); });
        })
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
    body._errorBar = errorBar;
    paneEl.appendChild(body);

    loadModule(moduleId).then(function (ent) {
      title.textContent = ent.manifest.name || moduleId;
      if (ent.module && ent.module.active === false) toggleBtn.textContent = '启用';
      return loadRecords(moduleId).catch(function () { return { items: [], total: 0 }; }).then(function () {
        renderComponents(body, ent.manifest, moduleId);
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

  // ------------------------------------------------------------------
  // 弹窗（工坊 / 修改 / 版本 复用）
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

    // 安装模式：一句话描述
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

    // 修改模式：指令输入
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
  }

  function resetPreview() {
    var m = modal;
    while (m.preview.firstChild) m.preview.removeChild(m.preview.firstChild);
    m.installBtn.disabled = true;
    m.upgradeBtn.disabled = true;
  }

  // ---- 预览渲染 ----
  function renderManifestPreview(previewEl, manifest, checks, permissions) {
    while (previewEl.firstChild) previewEl.removeChild(previewEl);
    var block = el('div', 'siu-preview-block');

    block.appendChild(el('div', 'siu-preview-name', manifest.name || ''));
    block.appendChild(el('div', 'siu-preview-desc', manifest.description || ''));

    // 字段表
    var fields = (manifest.schema && manifest.schema.fields) || [];
    if (fields.length) {
      var table = el('table', 'siu-table');
      var thead = el('thead');
      var trh = el('tr');
      ['字段', '类型', '必填'].forEach(function (h) {
        var th = el('th', null, h);
        trh.appendChild(th);
      });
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

    // checks
    if (checks && checks.length) {
      var checksWrap = el('div', 'siu-checks');
      checks.forEach(function (c) {
        var row = el('div', 'siu-check' + (c.ok ? '' : ' bad'));
        row.appendChild(el('span', 'ck', c.ok ? '✓' : '✗'));
        var txt = el('span', null, c.name || '');
        row.appendChild(txt);
        if (c.detail) row.appendChild(el('span', 'detail', ' · ' + c.detail));
        checksWrap.appendChild(row);
      });
      block.appendChild(checksWrap);
    }

    // 权限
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

  function doPreview() {
    var m = modal;
    var description = m.desc.value.trim();
    if (!description) { toast('先写一句你要的功能'); return; }
    resetPreview();
    api('/studio/preview', { method: 'POST', body: { description: description } })
      .then(function (json) {
        pending = { plan_token: json.plan_token, manifest: json.manifest, mode: 'install' };
        renderManifestPreview(m.preview, json.manifest, json.checks, (json.manifest && json.manifest.permissions));
        m.installBtn.disabled = false;
      })
      .catch(function (e) {
        var err = el('div', 'siu-error-bar', String((e && e.message) || '预览失败'));
        m.preview.appendChild(err);
      });
  }

  function doInstall() {
    if (!pending || pending.mode !== 'install') return;
    api('/studio/install', { method: 'POST', body: { plan_token: pending.plan_token, manifest: pending.manifest } })
      .then(function () {
        toast('模块已安装');
        closeModal();
        // 先刷新拿到最新 state.modules，再通知宿主重渲染 tab；否则宿主拿到旧列表
        return refresh().then(function () {
          ensurePanes();
          callHook(SIUStudio.onModulesChanged);
        });
      })
      .catch(function (e) { toast(String((e && e.message) || '安装失败')); });
  }

  // ---- 修改（revise）----
  function revise(moduleId) {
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

    // 先载入当前 manifest，供 diff 对照
    loadModule(moduleId).then(function (ent) {
      renderManifestPreview(m.preview, ent.manifest, [], (ent.manifest && ent.manifest.permissions));
      var hint = el('div', 'siu-preview-desc', '在下方输入修改指令，预览变更后再确认升级。');
      m.preview.appendChild(hint);
    }).catch(function () { /* 加载失败不阻塞指令输入 */ });

    openModal();
    m.instr.focus();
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

  function doReviseRequest() {
    var m = modal;
    var instruction = m.instr.value.trim();
    if (!instruction) { toast('先写修改指令'); return; }
    var moduleId = pending.moduleId;
    resetPreview();
    api('/studio/modules/' + encodeURIComponent(moduleId) + '/revise', { method: 'POST', body: { instruction: instruction } })
      .then(function (json) {
        pending.plan_token = json.plan_token;
        pending.manifest = json.manifest;
        renderDiff(m.preview, json.diff, json.manifest);
        m.upgradeBtn.disabled = false;
      })
      .catch(function (e) {
        m.preview.appendChild(el('div', 'siu-error-bar', String((e && e.message) || '修改预览失败')));
      });
  }

  function doUpgrade() {
    if (!pending || pending.mode !== 'upgrade') return;
    var moduleId = pending.moduleId;
    api('/studio/modules/' + encodeURIComponent(moduleId) + '/upgrade', {
      method: 'POST', body: { plan_token: pending.plan_token, manifest: pending.manifest }
    }).then(function () {
      toast('模块已升级');
      // 清掉旧缓存，拉新 manifest
      delete moduleCache[moduleId];
      closeModal();
      // 先刷新拿到最新 state.modules，再通知宿主重渲染 tab
      return refresh().then(function () {
        ensurePanes();
        callHook(SIUStudio.onModulesChanged);
        var pane = document.querySelector('.siu-mod-pane[data-studio-id="' + escKey(moduleId) + '"]');
        if (pane) renderPane(pane, moduleId);
      });
    }).catch(function (e) { toast(String((e && e.message) || '升级失败')); });
  }

  // ---- 版本 ----
  function showVersions(moduleId) {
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

  function loadVersions(moduleId) {
    var m = modal;
    while (m.versions.firstChild) m.versions.removeChild(m.versions.firstChild);
    m.versions.appendChild(el('div', 'siu-empty', '加载中…'));

    api('/studio/modules/' + encodeURIComponent(moduleId) + '/versions').then(function (json) {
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
        var no = el('div', 'v-no', v.version);
        info.appendChild(no);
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
    api('/studio/modules/' + encodeURIComponent(moduleId) + '/rollback', { method: 'POST', body: { version: version } })
      .then(function () {
        toast('已回滚到 ' + version);
        delete moduleCache[moduleId];
        closeModal();
        // 先刷新拿到最新 state.modules，再通知宿主重渲染 tab
        return refresh().then(function () {
          ensurePanes();
          callHook(SIUStudio.onModulesChanged);
          var pane = document.querySelector('.siu-mod-pane[data-studio-id="' + escKey(moduleId) + '"]');
          if (pane) renderPane(pane, moduleId);
        });
      })
      .catch(function (e) { toast(String((e && e.message) || '回滚失败')); });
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
    },
    revise: revise,
    showVersions: showVersions,
    onModulesChanged: null
  };

  window.SIUStudio = SIUStudio;
})();
