/*
 * SIU Alpha · Agent Runtime 最小 UI（Day2 演示闭环）。
 *
 * 只负责渲染与本地事件：计划步骤、每步结果、待确认写操作按钮。
 * 本文件 **不发起任何 fetch / XHR / WebSocket**；取数与落盘由集成线接线后，
 * 通过回调把结果喂回来。宿主侧接入点：
 *
 *   const rt = SIURuntime.mount(document.querySelector('#runtime-mount'));
 *   rt.setPlan(plan.steps);                       // 渲染计划
 *   rt.setStepResult(toolResult);                 // 追加某一步结果
 *   rt.showWriteRequest(preview, {               // 渲染确认面板
 *     onConfirm: function (preview) { 宿主拿到确认后再调后端写工具 }
 *   });
 */
(function (global) {
  'use strict';

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        if (key === 'class') {
          node.className = attrs[key];
        } else if (key === 'data-role') {
          node.setAttribute('data-role', attrs[key]);
        } else if (key.indexOf('on') === 0 && typeof attrs[key] === 'function') {
          node.addEventListener(key.slice(2).toLowerCase(), attrs[key]);
        } else {
          node.setAttribute(key, attrs[key]);
        }
      });
    }
    (children || []).forEach(function (child) {
      if (child == null) return;
      node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
    });
    return node;
  }

  function textNode(value) {
    return document.createTextNode(value == null ? '' : String(value));
  }

  function formatOutput(output) {
    if (output == null) return '（空）';
    if (typeof output === 'string') return output;
    try {
      return JSON.stringify(output, null, 2);
    } catch (err) {
      return String(output);
    }
  }

  function RuntimeView(container) {
    this.container = container;
    this.steps = [];
    this.results = [];
    this.writePreview = null;
    this.onConfirmWrite = null;
    this._render();
  }

  RuntimeView.prototype.setPlan = function (steps) {
    this.steps = steps || [];
    this._renderPlan();
  };

  RuntimeView.prototype.setStepResult = function (result) {
    this.results.push(result);
    this._renderResults();
  };

  RuntimeView.prototype.showWriteRequest = function (preview, handlers) {
    this.writePreview = preview || null;
    this.onConfirmWrite = (handlers && typeof handlers.onConfirm === 'function')
      ? handlers.onConfirm
      : null;
    this._renderConfirm();
  };

  RuntimeView.prototype.reset = function () {
    this.steps = [];
    this.results = [];
    this.writePreview = null;
    this.onConfirmWrite = null;
    this._render();
  };

  RuntimeView.prototype._render = function () {
    this.container.textContent = '';
    this.root = el('div', { 'class': 'siu-runtime' });
    this.planBox = el('div', { 'data-role': 'plan' });
    this.resultBox = el('div', { 'data-role': 'results' });
    this.confirmBox = el('div', { 'data-role': 'confirm' });
    this.root.appendChild(this.planBox);
    this.root.appendChild(this.resultBox);
    this.root.appendChild(this.confirmBox);
    this.container.appendChild(this.root);
    this._renderPlan();
    this._renderResults();
    this._renderConfirm();
  };

  RuntimeView.prototype._renderPlan = function () {
    if (!this.planBox) return;
    this.planBox.textContent = '';
    if (!this.steps.length) return;
    var title = el('h3', {}, ['计划步骤']);
    this.planBox.appendChild(title);
    var list = el('ol', { 'data-role': 'plan-steps' });
    this.steps.forEach(function (step, idx) {
      var reason = step.reason ? ' — ' + step.reason : '';
      var item = el('li', { 'data-role': 'plan-step', 'data-tool': step.tool_name }, [
        step.tool_name + reason,
      ]);
      list.appendChild(item);
    });
    this.planBox.appendChild(list);
  };

  RuntimeView.prototype._renderResults = function () {
    if (!this.resultBox) return;
    this.resultBox.textContent = '';
    if (!this.results.length) return;
    var title = el('h3', {}, ['每步结果']);
    this.resultBox.appendChild(title);
    var self = this;
    this.results.forEach(function (result) {
      var status = result.ok ? 'ok' : 'failed';
      var card = el('div', {
        'data-role': 'step-result',
        'data-tool': result.tool_name,
        'data-status': status,
      });
      var head = el('div', { 'class': 'rt-result-head' }, [
        result.tool_name + (result.ok ? ' ✓' : ' ✗'),
      ]);
      var body = el('pre', { 'class': 'rt-result-body' }, [formatOutput(result.output)]);
      card.appendChild(head);
      if (!result.ok) {
        card.appendChild(el('div', { 'class': 'rt-result-error' }, [
          '错误码 ' + result.error_code + '：' + (result.error_message || ''),
        ]));
      }
      card.appendChild(body);
      self.resultBox.appendChild(card);
    });
  };

  RuntimeView.prototype._renderConfirm = function () {
    if (!this.confirmBox) return;
    this.confirmBox.textContent = '';
    if (!this.writePreview) return;

    var title = el('h3', {}, ['待确认写入']);
    var detail = el('div', { 'data-role': 'write-preview' }, [
      '工具：' + this.writePreview.tool_name,
    ]);
    var args = el('pre', { 'class': 'rt-result-body' }, [
      formatOutput(this.writePreview.arguments),
    ]);
    var self = this;
    var btn = el('button', {
      'type': 'button',
      'data-role': 'confirm-write-btn',
      onClick: function () {
        if (typeof self.onConfirmWrite === 'function') {
          self.onConfirmWrite(self.writePreview);
        }
      },
    }, ['确认并写入待办']);

    this.confirmBox.appendChild(title);
    this.confirmBox.appendChild(detail);
    this.confirmBox.appendChild(args);
    this.confirmBox.appendChild(btn);
  };

  /**
   * 一次性把数据渲染进容器（Day2 演示入口）。
   * @param {HTMLElement} container 挂载点
   * @param {Object} data
   * @param {Array<{tool_name:string,arguments?:Object,reason?:string}>} [data.plan] 计划步骤
   * @param {Array<Object>} [data.results] 每步工具结果（ToolResult 形状）
   * @param {{tool_name:string,arguments?:Object}} [data.writePreview] 待确认写操作预览
   * @param {{onConfirm?:Function}} [data.handlers] 事件回调（不发 fetch）
   * @returns {RuntimeView}
   */
  function renderInto(container, data) {
    var view = new RuntimeView(container);
    data = data || {};
    if (Array.isArray(data.plan)) view.setPlan(data.plan);
    (Array.isArray(data.results) ? data.results : []).forEach(function (result) {
      view.setStepResult(result);
    });
    if (data.writePreview) {
      view.showWriteRequest(data.writePreview, data.handlers || {});
    }
    return view;
  }

  var SIURuntime = {
    /**
     * 挂载到容器元素，返回视图实例。
     * @param {HTMLElement} container
     * @returns {RuntimeView}
     */
    mount: function (container) {
      return new RuntimeView(container);
    },
    /** 一次性渲染入口：renderInto(container, data)。 */
    renderInto: renderInto,
    /** 暴露构造器，便于测试子类化。 */
    RuntimeView: RuntimeView
  };

  global.SIURuntime = SIURuntime;
})(window);
