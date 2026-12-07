/*
 * SIU alpha · 统一导航入口组件（原生 JS，可挂载）
 * ----------------------------------------------------------------------------
 * 职责边界（重要）：
 *  - 只负责渲染一组导航标签 + 在切换时更新宿主容器的 `data-alpha-view` 属性；
 *  - 不写死任何业务逻辑、不发起 fetch / XHR、不读取业务状态；
 *  - 不新建顶层 DOM 根节点：导航节点全部挂在宿主提供的容器（options.container）
 *    内部；面板内容由集成线自己根据回调里的 view.id 去切换。
 *
 * 暴露：
 *  - window.SIUShell.mount(container, { onNavigate }) -> 实例（一行挂载，推荐）
 *  - window.SIUShell.create(options)  -> 实例 { mount, destroy, setView, views, activeView }
 *  - window.SIUShell.DEFAULT_VIEWS    内置五标签配置（可被 options.views 覆盖）
 *
 * 实例方法：
 *  - mount()                       渲染导航标签并绑定事件；重复调用安全。
 *  - destroy()                     移除本组件生成的节点与事件监听。
 *  - setView(id)                   切到指定标签（校验 id 合法性），触发 onNavigate。
 *  - views / activeView            当前标签配置 / 当前激活标签 id。
 *
 * 回调签名：
 *  - onNavigate(view, ctx)
 *      view : { id, label }
 *      ctx  : { container, previousView, currentView }
 *
 * ----------------------------------------------------------------------------
 * 集成线如何把三个 script 标签接进 `SIU对话原型.html`（示例注释，原型文件本身
 * 由集成线独占修改，本组件不直接改原型）：
 *
 *   <!-- 1. 在 <head> 或 <body> 末尾并列引入 alpha 产品化线脚本 -->
 *   <script src="alpha_ui/shell.js"></script>
 *   <script src="tools/demo_data.js"></script>   <!-- 占位：演示数据前端侧接入时并列 -->
 *   <script src="packaging/...js"></script>      <!-- 占位：其余 alpha 组件并列接入 -->
 *
 *   <!-- 2. 宿主提供一个容器（组件不自己造根） -->
 *   <div id="alpha-shell-host"></div>
 *
 *   <!-- 3. 页面加载后挂载；业务面板切换由集成线在 onNavigate 里完成 -->
 *   <script>
 *     var shell = SIUShell.mount(
 *       document.getElementById('alpha-shell-host'),
 *       {
 *         activeView: 'chat',
 *         onNavigate: function (view, ctx) {
 *           // 例：集成线按 view.id 切换自己的业务面板
 *           // view.id ∈ 'chat' | 'workshop' | 'persona' | 'runtime' | 'settings'
 *           console.log('alpha view ->', view.id, 'previous =', ctx.previousView);
 *         }
 *       }
 *     );
 *   </script>
 * ----------------------------------------------------------------------------
 */
(function (global) {
  'use strict';

  /** 内置默认标签：对话 / 功能工坊 / 人格 / 执行 / 设置。 */
  var DEFAULT_VIEWS = [
    { id: 'chat',     label: '对话' },
    { id: 'workshop', label: '功能工坊' },
    { id: 'persona',  label: '人格' },
    { id: 'runtime',  label: '执行' },
    { id: 'settings', label: '设置' }
  ];

  function asElement(value) {
    if (value instanceof HTMLElement) return value;
    if (typeof value === 'string' && value) return document.querySelector(value);
    return null;
  }

  /**
   * @param {Object}   options
   * @param {HTMLElement|string} options.container  宿主容器（必填，选择器或元素）
   * @param {Array<{id:string,label:string}>} [options.views]  覆盖默认标签
   * @param {string}   [options.activeView]         初始激活标签 id
   * @param {Function} [options.onChange]           切换回调
   */
  function Shell(options) {
    options = options || {};
    this.container = asElement(options.container);
    if (!this.container) {
      throw new Error('SIUShell: options.container 必须提供一个有效的 HTMLElement 或选择器。');
    }
    this.views = (options.views && options.views.length ? options.views : DEFAULT_VIEWS.slice());
    this.activeView = null;
    this.onChange = typeof options.onChange === 'function' ? options.onChange : null;
    this._nav = null;
    this._buttons = [];
    this._bound = [];
    var self = this;
    this._onButtonClick = function (event) {
      var button = event.currentTarget;
      self.setView(button.getAttribute('data-alpha-tab'));
    };
  }

  Shell.prototype.mount = function () {
    if (this._nav) return this; // 已挂载，幂等
    var nav = document.createElement('nav');
    nav.className = 'alpha-shell-nav';
    nav.setAttribute('role', 'tablist');

    var self = this;
    this.views.forEach(function (view) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'alpha-shell-tab';
      button.setAttribute('data-alpha-tab', view.id);
      button.textContent = view.label;
      button.addEventListener('click', self._onButtonClick);
      self._bound.push(button);
      self._buttons.push(button);
      nav.appendChild(button);
    });

    this._nav = nav;
    this.container.appendChild(nav);

    var initial = this.views.some(function (v) { return v.id === self.activeView; })
      ? this.activeView
      : (this.views[0] && this.views[0].id);
    // 初始挂载只设置属性与高亮，不重复触发 onChange（由集成线自行决定首屏动作）。
    this._renderActive(initial);
    return this;
  };

  Shell.prototype._renderActive = function (id) {
    this.activeView = id;
    // 给宿主元素打视图标记：data-alpha-view="<id>"
    this.container.setAttribute('data-alpha-view', id);
    this._buttons.forEach(function (button) {
      var isActive = button.getAttribute('data-alpha-tab') === id;
      button.classList.toggle('is-active', isActive);
      button.setAttribute('aria-selected', isActive ? 'true' : 'false');
    });
  };

  /** 切换到指定标签；非法 id 抛错；合法则更新属性并触发 onChange。 */
  Shell.prototype.setView = function (id) {
    var found = this.views.some(function (v) { return v.id === id; });
    if (!found) {
      throw new Error('SIUShell: 未知视图 id "' + id + '"，可选：' +
        this.views.map(function (v) { return v.id; }).join(', '));
    }
    if (this.activeView === id) return this;

    var previousView = this.activeView;
    this._renderActive(id);

    var view = this.views.find(function (v) { return v.id === id; });
    if (this.onChange) {
      this.onChange(view, {
        container: this.container,
        previousView: previousView,
        currentView: id
      });
    }
    return this;
  };

  Shell.prototype.destroy = function () {
    this._bound.forEach(function (button) {
      button.removeEventListener('click', this._onButtonClick);
    }, this);
    if (this._nav && this._nav.parentNode) {
      this._nav.parentNode.removeChild(this._nav);
    }
    this._nav = null;
    this._buttons = [];
    this._bound = [];
    this.container.removeAttribute('data-alpha-view');
    return this;
  };

  /** 工厂：创建并返回一个未挂载的 Shell 实例。 */
  function create(options) {
    return new Shell(options);
  }

  /**
   * 一行挂载（推荐入口）。
   * @param {HTMLElement|string} container  宿主容器（元素或选择器）
   * @param {Object} [options]  { activeView, views, onNavigate }
   * @returns {Shell} 已挂载的实例
   */
  function mount(container, options) {
    var opts = options || {};
    var shell = new Shell({
      container: container,
      views: opts.views,
      activeView: opts.activeView,
      onChange: opts.onNavigate
    });
    return shell.mount();
  }

  global.SIUShell = {
    mount: mount,
    create: create,
    DEFAULT_VIEWS: DEFAULT_VIEWS
  };
})(typeof window !== 'undefined' ? window : this);
