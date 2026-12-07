/* SIU Alpha 面板（演示用，原生 JS，无构建）
 *
 * 由集成线挂在 SIU对话原型.html 末尾（<script src="/alpha/panel.js"></script>）。
 * 它只做三件事：拿 /alpha/* 的数据、渲染、把点击转成请求。
 * 假模型：后端用 siu_agent/demo_llm.py，响应里 manifest_by=demo 会在标题上标出来。
 */
(function () {
  'use strict';
  if (window.SIUAlpha) return;

  var state = { personas: [], picked: [], lastRun: null, lastRespond: null,
                q: '', task: '看看我这周的待办，帮我排个跟进', tab: 'persona' };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function api(path, body) {
    var opt = { method: body ? 'POST' : 'GET', headers: {}, credentials: 'same-origin' };
    var token = (window.SIU_TOKEN || localStorage.getItem('siu_auth_token') ||
                 localStorage.getItem('siu_token') || '');
    if (token) opt.headers['X-SIU-Token'] = token;
    if (body) {
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body);
    }
    return fetch(path, opt).then(function (r) {
      return r.json().then(function (j) { return { status: r.status, body: j }; });
    });
  }

  function root() {
    var r = document.getElementById('siuAlphaPanel');
    if (r) return r;
    r = el('div', 'siu-alpha-panel');
    r.id = 'siuAlphaPanel';
    r.setAttribute('data-alpha-panel', '1');
    r.style.cssText = 'position:fixed;right:16px;bottom:16px;width:380px;max-height:70vh;overflow:auto;' +
      'background:#1b1b1f;color:#eee;border:1px solid #333;border-radius:12px;padding:12px;' +
      'font:13px/1.5 system-ui,sans-serif;z-index:9999;box-shadow:0 8px 24px rgba(0,0,0,.4)';
    document.body.appendChild(r);
    return r;
  }

  function tabs(r) {
    var bar = el('div', 'siu-alpha-tabs');
    bar.style.cssText = 'display:flex;gap:8px;margin-bottom:8px';
    [['persona', '多人格'], ['runtime', '执行']].forEach(function (t) {
      var b = el('button', null, t[1]);
      b.setAttribute('data-alpha-tab', t[0]);
      b.style.cssText = 'flex:1;padding:6px;border-radius:8px;border:1px solid #444;background:' +
        (state.tab === t[0] ? '#3a3a44' : '#26262c') + ';color:#eee;cursor:pointer';
      b.onclick = function () { state.tab = t[0]; render(); };
      bar.appendChild(b);
    });
    var close = el('button', null, '×');
    close.style.cssText = 'padding:6px 10px;border-radius:8px;border:1px solid #444;background:#26262c;color:#eee;cursor:pointer';
    close.onclick = function () { r.style.display = 'none'; };
    bar.appendChild(close);
    r.appendChild(bar);
  }

  function renderPersona(r) {
    r.appendChild(el('div', null, '选 2 个角色问同一句，会出两段独立回答 + 一段综合（假模型）'))
      .style.cssText = 'margin:6px 0 8px;color:#aaa';
    var list = el('div');
    list.style.cssText = 'display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px';
    state.personas.forEach(function (p) {
      var on = state.picked.indexOf(p.id) >= 0;
      var b = el('button', null, p.name);
      b.setAttribute('data-alpha-persona', p.id);
      b.title = p.summary || '';
      b.style.cssText = 'padding:4px 10px;border-radius:999px;border:1px solid ' + (on ? '#7aa2ff' : '#444') +
        ';background:' + (on ? '#2b3a5e' : '#26262c') + ';color:#eee;cursor:pointer';
      b.onclick = function () {
        var i = state.picked.indexOf(p.id);
        if (i >= 0) state.picked.splice(i, 1);
        else if (state.picked.length < 4) state.picked.push(p.id);
        render();
      };
      list.appendChild(b);
    });
    r.appendChild(list);

    var q = el('textarea');
    q.id = 'siuAlphaQuestion';
    q.value = state.q;
    q.placeholder = '问一句，例如：这周该先做哪件事？';
    q.style.cssText = 'width:100%;height:56px;border-radius:8px;border:1px solid #444;background:#101014;color:#eee;padding:6px';
    q.oninput = function () { state.q = q.value; };
    r.appendChild(q);

    var go = el('button', null, '让选中的角色回答');
    go.id = 'siuAlphaAsk';
    go.style.cssText = 'margin-top:8px;width:100%;padding:8px;border-radius:8px;border:1px solid #4f6bb0;background:#2b3a5e;color:#fff;cursor:pointer';
    go.onclick = function () {
      var question = (q.value || '').trim();
      state.q = question;
      if (!question) { alert('先写一个问题'); return; }
      if (state.picked.length < 2) { alert('选 2 个角色'); return; }
      go.disabled = true;
      go.textContent = '生成中…';
      api('/alpha/persona/respond', { question: question, persona_ids: state.picked })
        .then(function (res) {
          go.disabled = false;
          go.textContent = '让选中的角色回答';
          if (res.status !== 200 || !res.body.ok) { alert('生成失败：' + ((res.body && res.body.error) || res.status)); return; }
          state.lastRespond = res.body;
          renderResult(r, res.body);
        })
        .catch(function (e) { go.disabled = false; go.textContent = '让选中的角色回答'; alert('请求失败：' + e); });
    };
    r.appendChild(go);

    // 切 Tab / 选角色会整块重绘，把上一次结果补回来，避免演示时内容凭空消失
    if (state.lastRespond) renderResult(r, state.lastRespond);
  }

  function renderResult(r, data) {
    var box = el('div');
    box.id = 'siuAlphaResult';
    box.style.cssText = 'margin-top:10px;border-top:1px solid #333;padding-top:8px';
    var engine = data.engine || data.manifest_by || '';
    if (engine) {
      var note = el('div', null, engine === 'model'
        ? '答案来源：真实模型'
        : '答案来源：内置规则（未接模型或模型不可用，不是模型输出）');
      note.setAttribute('data-persona-engine', engine);
      note.style.cssText = 'font-size:11px;margin-bottom:6px;color:' + (engine === 'model' ? '#7bd88f' : '#d8a657');
      box.appendChild(note);
    }
    (data.replies || []).forEach(function (rep, i) {
      var name = (state.personas.find(function (p) { return p.id === rep.persona_id; }) || {}).name || rep.persona_id;
      var d = el('div', 'siu-alpha-reply');
      d.setAttribute('data-alpha-reply', rep.persona_id);
      d.style.cssText = 'margin-bottom:8px;padding:8px;border-radius:8px;background:#22222a';
      d.appendChild(el('div', null, name + (rep.degraded ? '（降级）' : ''))).style.cssText = 'color:#8fb2ff;margin-bottom:4px';
      d.appendChild(el('div', null, rep.reply_text || ''));
      box.appendChild(d);
    });
    if (data.synthesis) {
      var s = el('div', 'siu-alpha-synthesis');
      s.id = 'siuAlphaSynthesis';
      s.style.cssText = 'padding:8px;border-radius:8px;background:#2a2340;border:1px solid #4a3a72';
      s.appendChild(el('div', null, '综合结论')).style.cssText = 'color:#c9a7ff;margin-bottom:4px';
      s.appendChild(el('div', null, data.synthesis.reply_text || ''));
      box.appendChild(s);
    }
    var old = document.getElementById('siuAlphaResult');
    if (old) old.remove();
    r.appendChild(box);
  }

  function renderRuntime(r) {
    r.appendChild(el('div', null, '说一句要做的事，Agent 读待办 → 给方案 → 你确认后才写入（假模型）'))
      .style.cssText = 'margin:6px 0 8px;color:#aaa';
    var t = el('input');
    t.id = 'siuAlphaTask';
    t.value = state.task;
    t.style.cssText = 'width:100%;padding:6px;border-radius:8px;border:1px solid #444;background:#101014;color:#eee';
    t.oninput = function () { state.task = t.value; };
    r.appendChild(t);

    var run = el('button', null, '让 Agent 看一遍');
    run.id = 'siuAlphaRun';
    run.style.cssText = 'margin-top:8px;width:100%;padding:8px;border-radius:8px;border:1px solid #4f6bb0;background:#2b3a5e;color:#fff;cursor:pointer';
    run.onclick = function () {
      run.disabled = true;
      api('/alpha/runtime/run', { task: (t.value || '').trim() }).then(function (res) {
        run.disabled = false;
        if (res.status !== 200 || !res.body.ok) { alert('失败：' + ((res.body && res.body.error) || res.status)); return; }
        state.lastRun = res.body;
        renderRun(r, res.body);
      }).catch(function (e) { run.disabled = false; alert('请求失败：' + e); });
    };
    r.appendChild(run);

    var old = document.getElementById('siuAlphaRunOut');
    if (old) old.remove();
    if (state.lastRun) renderRun(r, state.lastRun);
  }

  function renderRun(r, data) {
    var old = document.getElementById('siuAlphaRunOut');
    if (old) old.remove();
    var box = el('div');
    box.id = 'siuAlphaRunOut';
    box.style.cssText = 'margin-top:10px;border-top:1px solid #333;padding-top:8px';
    (data.steps || []).forEach(function (s, i) {
      var d = el('div', null, (i + 1) + '. ' + s.tool_name + (s.reason ? ' — ' + s.reason : ''));
      d.setAttribute('data-alpha-step', s.tool_name);
      d.style.cssText = 'margin-bottom:4px';
      box.appendChild(d);
    });
    var p = el('div', null, data.proposal || '');
    p.id = 'siuAlphaProposal';
    p.style.cssText = 'margin:8px 0;padding:8px;border-radius:8px;background:#22222a';
    box.appendChild(p);

    var btn = el('button', null, '确认写入待办');
    btn.id = 'siuAlphaConfirm';
    btn.style.cssText = 'width:100%;padding:8px;border-radius:8px;border:1px solid #4f8a5f;background:#1f3a28;color:#fff;cursor:pointer';
    btn.onclick = function () {
      api('/alpha/runtime/confirm', {
        title: '跟进：' + (state.lastRun && state.lastRun.task ? String(state.lastRun.task).slice(0, 16) : '待办'),
        confirmation_id: data.confirmation_id,
      }).then(function (res) {
        if (res.status !== 200 || !res.body.ok) { alert('写入被拒：' + ((res.body && res.body.error) || res.status)); return; }
        btn.disabled = true;
        btn.textContent = '已写入 ✓';
      }).catch(function (e) { alert('请求失败：' + e); });
    };
    box.appendChild(btn);
    r.appendChild(box);
  }

  function render() {
    var r = root();
    r.style.display = 'block';
    r.innerHTML = '';
    var head = el('div', null, 'SIU Alpha（演示）');
    head.style.cssText = 'font-weight:600;margin-bottom:6px';
    r.appendChild(head);
    tabs(r);
    if (state.tab === 'persona') renderPersona(r);
    else renderRuntime(r);
  }

  function open() {
    render();
    if (!state.personas.length) {
      api('/alpha/persona').then(function (res) {
        if (res.status === 200 && res.body.ok) { state.personas = res.body.items || []; render(); }
      });
    }
  }

  window.SIUAlpha = { open: open };

  function mountFab() {
    var b = el('button', null, 'Alpha');
    b.id = 'siuAlphaFab';
    b.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:9998;padding:8px 14px;border-radius:999px;' +
      'border:1px solid #4f6bb0;background:#2b3a5e;color:#fff;cursor:pointer;font:13px system-ui,sans-serif';
    b.onclick = open;
    document.body.appendChild(b);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mountFab);
  else mountFab();
})();
