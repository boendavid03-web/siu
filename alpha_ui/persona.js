/*
 * SIU Alpha · Persona 线最小可演示 UI（原生 JS，无构建步骤）。
 *
 * 挂载到 window.SIUPersona；本文件只做渲染与事件绑定，不发任何 fetch / XHR。
 * 人格列表、问题与引擎结果都由集成线通过 renderInto(container, data) 喂入；
 * 提问按钮触发 data.onAsk(question, personaIds)，外部跑完引擎后再把结果交给
 * renderResult(result) 渲染。
 *
 * 用法（外部页面）：
 *   <script src="alpha_ui/persona.js"></script>
 *   SIUPersona.renderInto(document.getElementById('app'), {
 *     personas: [{ id: 'INTJ', name: '布阵', summary: '...' }, ...],
 *     question: '可选：预填问题',
 *     result: null,  // 可选：引擎结果 { replies, synthesis }
 *     onAsk: function (question, personaIds) {
 *       // 外部调用 PersonaEngine.respond_multi(...)，拿到结果后：
 *       // SIUPersona.renderResult(result);
 *     }
 *   });
 */
(function (global) {
  'use strict';

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = text; }
    return node;
  }

  function PersonaPanel(container, data) {
    data = data || {};
    var self = {
      personas: [],
      nameById: {},
      onAsk: typeof data.onAsk === 'function' ? data.onAsk : null,
      els: {}
    };

    function buildLayout() {
      var panel = el('div', 'siu-persona-panel');

      var picker = el('div', 'siu-persona-picker');
      picker.appendChild(el('div', 'siu-persona-title', '选择人格（可多选，建议 2 个）'));
      var chips = el('div', 'siu-persona-chips');
      picker.appendChild(chips);

      var inputRow = el('div', 'siu-persona-input-row');
      var box = el('textarea', 'siu-persona-question');
      box.placeholder = '输入要问的问题，两个人格分别作答，最后出一段综合结论……';
      box.rows = 3;
      if (data.question) { box.value = data.question; }
      var askBtn = el('button', 'siu-persona-ask-btn', '提问');
      inputRow.appendChild(box);
      inputRow.appendChild(askBtn);

      var replies = el('div', 'siu-persona-replies');
      var synthesis = el('div', 'siu-persona-synthesis hidden');

      panel.appendChild(picker);
      panel.appendChild(inputRow);
      panel.appendChild(replies);
      panel.appendChild(synthesis);
      container.appendChild(panel);

      self.els = { chips: chips, box: box, askBtn: askBtn, replies: replies, synthesis: synthesis };
    }

    function renderPersonas(personas) {
      self.personas = personas || [];
      self.nameById = {};
      var chips = self.els.chips;
      chips.textContent = '';
      self.personas.forEach(function (p) {
        self.nameById[p.id] = p.name;
        var label = el('label', 'siu-persona-chip');
        var checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.value = p.id;
        checkbox.className = 'siu-persona-check';
        var text = el('span', 'siu-persona-chip-text', p.name + ' · ' + p.id);
        if (p.summary) { text.title = p.summary; }
        label.appendChild(checkbox);
        label.appendChild(text);
        chips.appendChild(label);
      });
    }

    function getSelected() {
      var boxes = self.els.chips.querySelectorAll('.siu-persona-check:checked');
      return Array.prototype.map.call(boxes, function (b) { return b.value; });
    }

    function replyCard(reply) {
      var card = el('div', 'siu-persona-card');
      var meta = el('div', 'siu-persona-card-meta');
      var name = self.nameById[reply.persona_id] || reply.persona_id;
      meta.appendChild(el('span', 'siu-persona-card-name', name));
      if (reply.degraded) {
        meta.appendChild(el('span', 'siu-persona-badge', '降级 · ' + (reply.degrade_reason || 'unavailable')));
      }
      card.appendChild(meta);
      card.appendChild(el('div', 'siu-persona-card-body', reply.reply_text || '（无正文）'));
      return card;
    }

    function renderResult(result) {
      if (!result) { return; }
      var replies = self.els.replies;
      replies.textContent = '';
      var engine = result.engine || result.manifest_by || '';
      if (engine) {
        var isModel = engine === 'model';
        var note = el('div', 'siu-persona-engine',
          isModel ? '答案来源：真实模型' : '答案来源：内置规则（未接模型或模型不可用，不是模型输出）');
        note.setAttribute('data-persona-engine', engine);
        replies.appendChild(note);
      }
      (result.replies || []).forEach(function (reply) {
        replies.appendChild(replyCard(reply));
      });

      var syn = result.synthesis;
      var synBox = self.els.synthesis;
      synBox.textContent = '';
      if (syn && (syn.reply_text || syn.degraded)) {
        synBox.classList.remove('hidden');
        var head = el('div', 'siu-persona-card-meta');
        head.appendChild(el('span', 'siu-persona-card-name', '综合结论'));
        if (syn.degraded) {
          head.appendChild(el('span', 'siu-persona-badge', '降级 · ' + (syn.degrade_reason || 'unavailable')));
        }
        synBox.appendChild(head);
        synBox.appendChild(el('div', 'siu-persona-card-body', syn.reply_text || '（无正文）'));
      }
    }

    function clearResult() {
      self.els.replies.textContent = '';
      self.els.synthesis.textContent = '';
      self.els.synthesis.classList.add('hidden');
    }

    function bindEvents() {
      self.els.askBtn.addEventListener('click', function () {
        var question = self.els.box.value.trim();
        var ids = getSelected();
        if (!question) { self.els.box.focus(); return; }
        if (!ids.length) { return; }
        clearResult();
        if (typeof self.onAsk === 'function') {
          self.onAsk(question, ids);
        }
      });
    }

    buildLayout();
    renderPersonas(data.personas);
    bindEvents();
    if (data.result) { renderResult(data.result); }

    return {
      renderPersonas: renderPersonas,
      renderResult: renderResult,
      getSelected: getSelected,
      clear: clearResult
    };
  }

  var panels = [];

  var api = {
    /**
     * 渲染人格面板到容器。
     * @param {HTMLElement} container 挂载节点
     * @param {Object} data { personas, question?, result?, onAsk? }
     * @returns {Object} 面板句柄（renderResult / getSelected / clear）
     */
    renderInto: function (container, data) {
      if (!container) { throw new Error('SIUPersona.renderInto: container 不能为空'); }
      var panel = PersonaPanel(container, data);
      panels.push(panel);
      return panel;
    },
    /** 兼容旧入口：等价于 renderInto(container, { personas, onAsk })。 */
    mount: function (container, opts) {
      opts = opts || {};
      return api.renderInto(container, {
        personas: opts.personas,
        question: opts.question,
        result: opts.result,
        onAsk: opts.onAsk
      });
    },
    /** 渲染最近一次面板的引擎结果；多面板时建议持有 renderInto 返回的句柄调用。 */
    renderResult: function (result) {
      if (panels.length) { panels[panels.length - 1].renderResult(result); }
    }
  };

  global.SIUPersona = api;
})(window);
