/*
 * SIU 2.3 Studio · 纯渲染层（studio_ui/render.js）
 * 只负责把 manifest + records 渲染成 DOM 片段：不 fetch、不读全局 state、不碰网络。
 * 对外全局：window.SIUStudioRender。IIFE 包裹，ES5 保守语法。
 * 约定：用户数据一律 textContent 赋值；禁止 innerHTML 拼数据。
 */
(function () {
  'use strict';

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

  function resolveFields(manifest, comp) {
    var keys = comp.fields || [];
    return keys.map(function (k) {
      var f = fieldByKey(manifest, k);
      return { key: k, label: f ? f.label : k, field: f };
    });
  }

  // ------------------------------------------------------------------
  // 字段控件（录入态）
  // ------------------------------------------------------------------
  function fieldControl(field) {
    var f = field || {};
    var t = f.type || 'text';
    var ctrl;

    if (t === 'bool') {
      ctrl = document.createElement('input');
      ctrl.type = 'checkbox';
      ctrl.checked = !!f.default;
    } else if (t === 'enum') {
      ctrl = document.createElement('select');
      var empty = el('option', null, '未选择');
      empty.value = '';
      ctrl.appendChild(empty);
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
      if (f.max_len) ctrl.maxLength = f.max_len;
    } else {
      ctrl = document.createElement('input');
      ctrl.type = (t === 'number') ? 'number' : (t === 'date') ? 'date' : (t === 'time') ? 'time' : 'text';
      ctrl.value = safeText(f.default);
      if (t === 'number') {
        ctrl.step = 'any';
        if (f.lo !== undefined && f.lo !== null) ctrl.min = f.lo;
        if (f.hi !== undefined && f.hi !== null) ctrl.max = f.hi;
      } else if (f.max_len) {
        ctrl.maxLength = f.max_len;
      }
    }
    ctrl.setAttribute('data-studio-field', escKey(f.key || ''));
    return ctrl;
  }

  // ------------------------------------------------------------------
  // 展示文本（安装态）：按类型截断/格式化
  // ------------------------------------------------------------------
  function formatValue(field, value) {
    if (value === null || value === undefined) return '';
    var f = field || {};
    var t = f.type || 'text';
    if (t === 'bool') return value ? '是' : '否';
    var s = String(value);
    if (t === 'text' && s.length > 40) s = s.slice(0, 40) + '…';
    if (t === 'long_text' && s.length > 60) s = s.slice(0, 60) + '…';
    return s;
  }

  // ------------------------------------------------------------------
  // 组件构建
  // ------------------------------------------------------------------
  function buildForm(frag, manifest, comp, opts, controls, errNodes) {
    var rows = resolveFields(manifest, comp);
    var form = el('form', 'siu-form');

    rows.forEach(function (r) {
      var f = r.field || { key: r.key, label: r.label, type: 'text', required: false, options: [], default: '' };
      var wrap = el('div', 'siu-field');
      var label = el('label');
      label.appendChild(el('span', null, r.label));
      if (f.required) label.appendChild(el('span', 'req', '*'));
      wrap.appendChild(label);

      var ctrl = fieldControl(f);
      wrap.appendChild(ctrl);

      var errNode = el('div', 'siu-field-error');
      errNode.hidden = true;
      wrap.appendChild(errNode);

      controls[r.key] = { ctrl: ctrl, err: errNode, field: f };
      form.appendChild(wrap);
    });

    var submit = el('button', 'siu-btn primary', comp.submit_label || '保存');
    submit.setAttribute('type', 'submit');
    submit.setAttribute('data-studio-submit', '');
    form.appendChild(submit);

    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      if (typeof opts.onSubmit === 'function') opts.onSubmit(readData(controls));
    });

    frag.appendChild(form);
  }

  function readData(controls) {
    var data = {};
    Object.keys(controls).forEach(function (k) {
      var c = controls[k];
      var f = c.field;
      if (f.type === 'bool') {
        data[k] = !!c.ctrl.checked;
      } else if (f.type === 'number') {
        var v = c.ctrl.value.trim();
        if (v === '') { if (f.required) data[k] = ''; }
        else data[k] = Number(v);
      } else {
        data[k] = c.ctrl.value;
      }
    });
    return data;
  }

  function buildList(frag, manifest, comp, records, opts) {
    var rows = resolveFields(manifest, comp);
    var wrap = el('div', 'siu-list');
    wrap.setAttribute('data-studio-records', '');

    if (!records.length) {
      wrap.appendChild(el('div', 'siu-empty', comp.empty_text || '还没有记录'));
      frag.appendChild(wrap);
      return;
    }

    records.forEach(function (rec) {
      var row = el('div', 'studio-record');
      var body = el('div', 'rec-body');
      rows.forEach(function (r) {
        var data = rec.data || {};
        var line = el('div', 'rec-row');
        line.appendChild(el('small', null, r.label));
        line.appendChild(el('span', null, formatValue(r.field, data[r.key])));
        body.appendChild(line);
      });
      row.appendChild(body);

      var del = el('button', 'siu-btn danger rec-del', '删除');
      del.setAttribute('data-studio-delete', String(rec.rid));
      del.addEventListener('click', function () {
        if (typeof opts.onDelete === 'function') opts.onDelete(rec.rid);
      });
      row.appendChild(del);
      wrap.appendChild(row);
    });

    frag.appendChild(wrap);
  }

  function buildCards(frag, manifest, comp, records) {
    var rows = resolveFields(manifest, comp);
    var grid = el('div', 'siu-card-grid');
    if (!records.length) {
      grid.appendChild(el('div', 'siu-empty', comp.empty_text || '还没有记录'));
      frag.appendChild(grid);
      return;
    }
    records.forEach(function (rec) {
      var card = el('div', 'siu-card');
      var first = rows[0];
      if (first) card.appendChild(el('div', 'card-title', formatValue(first.field, (rec.data || {})[first.key])));
      rows.forEach(function (r) {
        if (first && r.key === first.key) return;
        var line = el('div', 'card-row');
        line.appendChild(el('span', null, r.label + '：'));
        line.appendChild(el('span', null, formatValue(r.field, (rec.data || {})[r.key])));
        card.appendChild(line);
      });
      grid.appendChild(card);
    });
    frag.appendChild(grid);
  }

  function buildDetail(frag, manifest, comp, records) {
    var rows = resolveFields(manifest, comp);
    if (!records.length) {
      frag.appendChild(el('div', 'siu-empty', comp.empty_text || '还没有记录'));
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
    frag.appendChild(detail);
  }

  function buildTimeline(frag, manifest, comp, records) {
    var wrap = el('div', 'siu-timeline');
    if (!records.length) {
      wrap.appendChild(el('div', 'siu-empty', comp.empty_text || '还没有记录'));
      frag.appendChild(wrap);
      return;
    }
    var dateField = comp.date_field || (comp.fields && comp.fields[0]) || null;
    records.forEach(function (rec) {
      var item = el('div', 'siu-tl-item');
      var when = dateField ? safeText((rec.data || {})[dateField]) : safeText(rec.created_at);
      item.appendChild(el('div', 'siu-tl-time', when));
      var body = el('div', 'siu-tl-body');
      resolveFields(manifest, comp).forEach(function (r) {
        var line = el('div', null);
        line.appendChild(el('span', null, r.label + '：'));
        line.appendChild(el('span', null, formatValue(r.field, (rec.data || {})[r.key])));
        body.appendChild(line);
      });
      item.appendChild(body);
      wrap.appendChild(item);
    });
    frag.appendChild(wrap);
  }

  function buildChartPlaceholder(frag, comp) {
    var box = el('div', 'siu-chart-ph');
    box.appendChild(el('div', 'ph-title', comp.title || '图表占位'));
    var bound = comp.field || (comp.fields || []).join('、');
    box.appendChild(el('div', null, '绑定字段：' + (bound || '（未指定）')));
    frag.appendChild(box);
  }

  // ------------------------------------------------------------------
  // 主入口：返回 DocumentFragment
  // opts: { onSubmit(data), onDelete(rid) }
  // 返回片段上挂 controller：readData / setFieldErrors / clearErrors
  // ------------------------------------------------------------------
  function renderLayout(manifest, records, opts) {
    opts = opts || {};
    records = records || [];
    var frag = document.createDocumentFragment();
    var controls = {};
    var errNodes = {};

    var comps = (manifest && manifest.layout && manifest.layout.components) || [];
    comps.forEach(function (comp) {
      switch (comp.type) {
        case 'section':
          frag.appendChild(el('div', 'siu-section', comp.title || ''));
          break;
        case 'form':
          buildForm(frag, manifest, comp, opts, controls, errNodes);
          break;
        case 'list':
          buildList(frag, manifest, comp, records, opts);
          break;
        case 'card':
          buildCards(frag, manifest, comp, records);
          break;
        case 'detail':
          buildDetail(frag, manifest, comp, records);
          break;
        case 'timeline':
          buildTimeline(frag, manifest, comp, records);
          break;
        case 'chart_placeholder':
          buildChartPlaceholder(frag, comp);
          break;
        default:
          // 未知组件类型静默跳过，不崩页面
          break;
      }
    });

    frag.controller = {
      readData: function () { return readData(controls); },
      setFieldErrors: function (fe) {
        if (!fe) return;
        Object.keys(fe).forEach(function (k) {
          var c = controls[k];
          if (c) { c.err.textContent = safeText(fe[k]); c.err.hidden = false; }
        });
      },
      clearErrors: function () {
        Object.keys(controls).forEach(function (k) {
          controls[k].err.hidden = true;
          controls[k].err.textContent = '';
        });
      }
    };
    return frag;
  }

  window.SIUStudioRender = {
    VERSION: '2.3.0',
    fieldControl: fieldControl,
    formatValue: formatValue,
    renderLayout: renderLayout
  };
})();
