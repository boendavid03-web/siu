# -*- coding: utf-8 -*-
"""SIU 桌面版启动器（.pyw，pythonw 启动，无控制台窗口）。

流程（契约 §6 + 健壮性修订）：
1. GET http://127.0.0.1:8787/health（1.5s 超时，最多 3 次退避重试）。
2. 健康 -> 直接开窗；不健康 -> 命名 Mutex 防重复，拿到锁后再查一次 health，
   仍不健康才按两级顺序拉起 siu_deepseek_proxy.py：
     a. pythonw.exe（CREATE_NO_WINDOW|DETACHED_PROCESS，stdout/stderr 接 devnull），
        最多等 10s；
     b. 若仍不健康，只杀掉自己刚拉起并记录的 PID（绝不按名字批量杀），
        改用同目录 python.exe + CREATE_NO_WINDOW 再拉一次，最多等 15s。
   两次都失败弹原生错误并退出（提示可双击 启动SIU对话.bat 或等 watchdog 重启）。
3. 开窗后端优先级：pywebview -> PySide6 QtWebEngine -> Edge --app；逐级降级。
4. 关闭窗口不杀代理进程；不写任何含密钥的日志；不动 watchdog / guard / 计划任务。

自测闸门（正常双击入口不设置）：
- SIU_PROXY_PORT / SIU_PROXY_HOST：覆盖代理地址（测试 8799 实例用）。
- SIU_LAUNCH_NO_WINDOW=1：只做代理拉起与健康检查，不开窗口。
"""

import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from pathlib import Path

# pythonw 下 sys.stdout/stderr 可能为 None，Qt 或运行时写入会崩溃，先兜底到 DEVNULL
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace")

# 桌面壳日志：pythonw 没有控制台，出问题只能靠日志文件复盘。
# 只记录启动/端口/后端/异常栈，绝不记录 Key 或任何请求正文。
LOG_PATH = os.path.join(tempfile.gettempdir(), "siu_desktop.log")


def log(message):
    try:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write("[%s] [pid %s] %s\n" % (stamp, os.getpid(), message))
    except Exception:
        pass

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
PROXY_SCRIPT = os.path.join(PROJECT_ROOT, "siu_deepseek_proxy.py")
PAUSE_FLAG = os.path.join(PROJECT_ROOT, "siu_background.off")
START_IN_TRAY = "--tray" in sys.argv[1:]

PROXY_HOST = os.environ.get("SIU_PROXY_HOST", "127.0.0.1")
PROXY_PORT = os.environ.get("SIU_PROXY_PORT", "8787")
HEALTH_URL = "http://%s:%s/health" % (PROXY_HOST, PROXY_PORT)
APP_URL = "http://%s:%s/" % (PROXY_HOST, PROXY_PORT)

# 自测闸门：置 1 时只做代理拉起/健康检查，不打开窗口
HEADLESS_TEST = os.environ.get("SIU_LAUNCH_NO_WINDOW", "") == "1"

APP_TITLE = "SIU"
WIN_WIDTH, WIN_HEIGHT = 1280, 860
# 单实例锁按端口分开：同一个端口只允许一个桌面壳；不同端口（演示 8796 / 真实 8787）
# 互不影响——否则一个已在跑的实例会把另一个端口的测试或演示实例顶掉。
MUTEX_NAME = r"Local\SIUDesktopLaunch_%s" % PROXY_PORT
GUI_MUTEX_NAME = r"Local\SIUDesktopGUI_%s" % PROXY_PORT
# 第二个实例唤起已有窗口用的命名事件（同样按端口隔离）。
# 只靠跨进程 ShowWindow 唤不醒 Qt 用 hide() 收进托盘的窗口——Qt 侧窗口状态还是隐藏，
# 原生还原会被 Qt 覆盖回去；所以由 GUI 进程自己开定时器等这个事件，收到就 showNormal()。
SHOW_EVENT_NAME = r"Local\SIUDesktopShow_%s" % PROXY_PORT
EDGE_PATH = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
ERROR_ALREADY_EXISTS = 183

HEALTH_TIMEOUT = 1.5
SPAWN_PYW_WAIT = 10.0      # 第一阶段 pythonw 等待时长
SPAWN_PYEXE_WAIT = 15.0    # 第二阶段 python.exe 等待时长
SPAWN_CONTENDER_WAIT = 25.0  # 已有其他启动器在拉起时的等待时长

# 桌面窗口不可用、降到浏览器时置 1：open_edge 会把提示参数带进 URL
FALLBACK_FLAG = {"on": False}

FALLBACK_HINT = ("可先双击项目里的启动SIU对话.bat（浏览器打开）；"
                 "想用桌面窗口请先双击「安装桌面壳.bat」联网安装 PySide6。")


# ---------------------------------------------------------------- 健康检查
def health_ok(timeout=HEALTH_TIMEOUT):
    """单次健康检查；任何异常都视为不健康。"""
    try:
        req = urllib.request.Request(HEALTH_URL, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200) == 200
    except Exception:
        return False


def port_taken_by_other(timeout=1.0):
    """端口能连上、但 /health 不通 —— 说明是别的程序占着这个端口。"""
    try:
        with socket.create_connection((PROXY_HOST, int(PROXY_PORT)), timeout=timeout):
            pass
    except Exception:
        return False
    return not health_ok(timeout=timeout)


def initial_health_check():
    """1.5s 超时，最多 3 次（含首次），退避 0 / 2s / 4s。"""
    backoffs = (0.0, 2.0, 4.0)
    for delay in backoffs:
        if delay:
            time.sleep(delay)
        if health_ok():
            return True
    return False


def wait_health(max_seconds, interval=1.0):
    """轮询等待代理就绪。"""
    deadline = time.monotonic() + max_seconds
    while time.monotonic() < deadline:
        if health_ok():
            return True
        time.sleep(interval)
    return health_ok()


# ---------------------------------------------------------------- 命名 Mutex
def acquire_mutex():
    """返回 (handle, already_exists)。handle 为 None 表示获取失败。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    handle = k32.CreateMutexW(None, False, MUTEX_NAME)
    already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    if not handle:
        return None, already
    return handle, already


def release_mutex(handle):
    if handle:
        try:
            ctypes.WinDLL("kernel32").CloseHandle(handle)
        except Exception:
            pass


# ---------------------------------------------------------------- GUI 单实例
def acquire_gui_mutex():
    """GUI 单实例锁：返回 (handle, already_exists)。整进程生命周期持有，不提前释放。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    handle = k32.CreateMutexW(None, False, GUI_MUTEX_NAME)
    already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    if not handle:
        return None, already
    return handle, already


def create_show_event():
    """GUI 进程侧：建自动复位命名事件（等第二个实例 SetEvent）。失败返回 None。"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateEventW.restype = ctypes.c_void_p
        handle = k32.CreateEventW(None, False, False, SHOW_EVENT_NAME)
        return handle or None
    except Exception:
        return None


def signal_show_event():
    """第二个实例侧：唤醒已有 GUI 窗口。成功返回 True。"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenEventW.restype = ctypes.c_void_p
        handle = k32.OpenEventW(0x0002, False, SHOW_EVENT_NAME)  # EVENT_MODIFY_STATE
        if not handle:
            return False
        k32.SetEvent(ctypes.c_void_p(handle))
        k32.CloseHandle(ctypes.c_void_p(handle))
        return True
    except Exception:
        return False


def recall_existing_window():
    """已有 GUI 实例在运行时，枚举顶层窗口按标题找到主窗口并还原到前台；找不到返回 False。"""
    try:
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        matches = []

        class WINDOWPLACEMENT(ctypes.Structure):
            _fields_ = [
                ("length", wintypes.UINT),
                ("flags", wintypes.UINT),
                ("showCmd", wintypes.UINT),
                ("ptMinPosition", wintypes.POINT),
                ("ptMaxPosition", wintypes.POINT),
                ("rcNormalPosition", wintypes.RECT),
            ]

        def _normal_area(hwnd):
            wp = WINDOWPLACEMENT()
            wp.length = ctypes.sizeof(WINDOWPLACEMENT)
            if not user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
                return 0
            r = wp.rcNormalPosition
            return max(0, r.right - r.left) * max(0, r.bottom - r.top)

        def _enum_cb(hwnd, _lparam):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if buf.value == APP_TITLE:
                    matches.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        if not matches:
            return False
        # 标题为 SIU 的句柄不止一个；优先还原正常尺寸最大的主窗口，避免拉到托盘/提示用的小窗口。
        hwnd = max(matches, key=_normal_area)
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 解释器定位
def _interpreter_candidates(binary):
    """Python310 -> sys.executable 同目录 -> 留给 py -3 兜底。"""
    candidates = []
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(os.path.join(
            local_app, "Programs", "Python", "Python310", binary))
    exe_dir = os.path.dirname(sys.executable or "")
    if exe_dir:
        candidates.append(os.path.join(exe_dir, binary))
    return [c for c in candidates if c]


def _py_launcher_executable():
    """通过 py -3 定位解释器路径；失败返回 None。"""
    try:
        out = subprocess.run(
            ["py", "-3", "-c", "import sys; print(sys.executable)"],
            capture_output=True, text=True, timeout=5,
            creationflags=CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        if out.returncode == 0:
            return out.stdout.strip() or None
    except Exception:
        pass
    return None


def resolve_pythonw():
    """按契约顺序找 pythonw.exe：Python310 -> sys.executable 同目录 -> py -3 换 pythonw。"""
    for cand in _interpreter_candidates("pythonw.exe"):
        if os.path.isfile(cand):
            return cand
    exe = _py_launcher_executable()
    if exe:
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(w):
            return w
    return None


def resolve_python_exe():
    """找同系列 python.exe：Python310 -> sys.executable 同目录 -> py -3 定位。"""
    for cand in _interpreter_candidates("python.exe"):
        if os.path.isfile(cand):
            return cand
    exe = _py_launcher_executable()
    if exe and os.path.isfile(exe):
        return exe
    return None


# ---------------------------------------------------------------- 代理拉起
def spawn_proxy(interpreter, detached):
    """拉起代理子进程；返回 Popen 句柄（用于只跟踪自己记录的 PID）。"""
    flags = CREATE_NO_WINDOW
    if detached:
        flags |= DETACHED_PROCESS
    return subprocess.Popen(
        [interpreter, PROXY_SCRIPT],
        cwd=PROJECT_ROOT,
        creationflags=flags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def terminate_child(child):
    """只终止自己记录的子进程；进程已退出则跳过。不按名字批量杀。"""
    if child is None:
        return
    try:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=3)
    except Exception:
        pass


def ensure_proxy():
    """确保代理就绪。返回 (ok, error_message)。"""
    if port_taken_by_other():
        log("port %s 被其他程序占用（能连上但 /health 不通）" % PROXY_PORT)
        return False, ("端口 %s 已被其他程序占用。\n"
                       "请关掉占用该端口的程序，或设置环境变量 SIU_PROXY_PORT 换一个端口后重试。"
                       % PROXY_PORT)
    if initial_health_check():
        log("后台已在运行：%s" % HEALTH_URL)
        return True, None
    log("后台未就绪，开始拉起本地代理（%s）" % PROXY_SCRIPT)

    handle, already = acquire_mutex()
    try:
        if not already:
            # 拿到锁后再检查一次 health，避免重复拉起代理
            if not health_ok():
                # 第一阶段：pythonw.exe（本机环境下 pythonw 拉起可能秒退/断连）
                pyw = resolve_pythonw()
                child = None
                if pyw:
                    log("阶段 1：用 %s 拉起代理" % pyw)
                    child = spawn_proxy(pyw, detached=True)
                else:
                    log("阶段 1 跳过：找不到 pythonw.exe")

                if not wait_health(SPAWN_PYW_WAIT, interval=1.0):
                    log("阶段 1 超时（%.0fs），清理自己拉起的子进程后改用 python.exe" % SPAWN_PYW_WAIT)
                    # 只杀自己刚拉起并记录的 PID，绝不按名字批量杀
                    terminate_child(child)

                    # 第二阶段：同目录 python.exe + CREATE_NO_WINDOW
                    py_exe = resolve_python_exe()
                    if py_exe is None:
                        log("阶段 2 失败：找不到 python.exe")
                        return False, "找不到可用的 python.exe / pythonw.exe，无法拉起本地代理。"
                    log("阶段 2：用 %s 拉起代理" % py_exe)
                    spawn_proxy(py_exe, detached=False)

                    if not wait_health(SPAWN_PYEXE_WAIT, interval=1.0):
                        log("阶段 2 超时（%.0fs），代理仍未就绪" % SPAWN_PYEXE_WAIT)
                        if port_taken_by_other():
                            return False, ("端口 %s 已被其他程序占用。\n"
                                           "请关掉占用该端口的程序，或设置环境变量 SIU_PROXY_PORT 换一个端口后重试。"
                                           % PROXY_PORT)
                        return False, "本地代理在两次尝试（pythonw / python.exe）后仍未就绪。"
                log("阶段 1 成功：代理已就绪")
        else:
            # 已有其他启动器在拉起：统一轮询等待，不重复 spawn
            if not wait_health(SPAWN_CONTENDER_WAIT, interval=1.0):
                return False, "本地代理在 %d 秒内未就绪。" % int(SPAWN_CONTENDER_WAIT)
        return True, None
    finally:
        release_mutex(handle)


def clear_pause():
    """用户重新打开入口时，解除上一次「退出后台」留下的暂停标记。"""
    try:
        if os.path.exists(PAUSE_FLAG):
            os.remove(PAUSE_FLAG)
    except Exception:
        pass


def stop_background():
    """托盘里的「退出 SIU」：先落暂停标记，避免看门狗立刻拉起，再让代理自杀。"""
    try:
        Path(PAUSE_FLAG).write_text(str(time.time()), encoding="utf-8")
    except Exception:
        pass
    # 看门狗可能刚好在重启周期里；多补两枪，确保「退出 SIU」落定。
    for _ in range(3):
        try:
            req = urllib.request.Request(
                APP_URL + "shutdown", data=b"{}", method="POST",
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=2).read()
        except Exception:
            pass
        time.sleep(0.6)
        if not health_ok(timeout=0.6):
            break


# ---------------------------------------------------------------- 原生错误提示
def native_error(title, message):
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        messagebox.showerror(title, message)
        root.destroy()
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
    except Exception:
        pass


# ---------------------------------------------------------------- 开窗后端
def open_webview():
    """后端 1：pywebview（仅在 import 成功时使用）。"""
    import webview  # noqa: F401  ImportError 会向上抛出，由主流程降级
    webview.create_window(APP_TITLE, APP_URL, width=WIN_WIDTH, height=WIN_HEIGHT)
    webview.start()
    return "pywebview"


def set_windows_app_id():
    """让 Windows 任务栏按 SIU 自己的身份分组/取图标，而不是回退到 pythonw 的文件图标。"""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SIU.Desktop")
    except Exception:
        pass


def apply_native_icon(win):
    """Qt 在 Windows 标题栏上不一定吃 setWindowIcon；直接给 HWND 设 ICON_SMALL/ICON_BIG。"""
    ico_path = os.path.join(PROJECT_ROOT, "siu_icon_u.ico")
    if not os.path.exists(ico_path):
        return
    try:
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                     ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.SendMessageW.restype = wintypes.LPARAM
        hwnd = wintypes.HWND(int(win.winId()))
        hsmall = user32.LoadImageW(None, ico_path, 1, 16, 16, 0x10)   # IMAGE_ICON / LR_LOADFROMFILE
        hbig = user32.LoadImageW(None, ico_path, 1, 32, 32, 0x10)
        if hsmall:
            user32.SendMessageW(hwnd, 0x0080, 0, hsmall)             # WM_SETICON / ICON_SMALL
        if hbig:
            user32.SendMessageW(hwnd, 0x0080, 1, hbig)              # WM_SETICON / ICON_BIG
        win._native_icons = [h for h in (hsmall, hbig) if h]
    except Exception:
        pass


def build_siu_icon(size=256):
    """按前端 .brand-symbol 的设计画应用图标：不对称圆角、衬线 U、暖橙底。"""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPen, QPixmap

    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # 与 CSS 对齐：11px / 11px / 11px / 4px，按 34px 原稿等比缩放
    s = float(size)
    r = s * 11.0 / 34.0
    r_bl = s * 4.0 / 34.0
    path = QPainterPath()
    path.moveTo(r, 0)
    path.lineTo(s - r, 0)
    path.quadTo(s, 0, s, r)
    path.lineTo(s, s - r)
    path.quadTo(s, s, s - r, s)
    path.lineTo(r_bl, s)
    path.quadTo(0, s, 0, s - r_bl)
    path.lineTo(0, r)
    path.quadTo(0, 0, r, 0)

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#C96442"))
    p.drawPath(path)

    # inset 0 0 0 1px rgba(255,255,255,.14)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 36), max(1.0, s / 170.0)))
    p.drawPath(path)

    families = set(QFontDatabase.families())
    for family in ("Noto Serif SC", "Songti SC", "STSong", "Georgia", "Times New Roman", "SimSun"):
        if family in families:
            font = QFont(family)
            break
    else:
        font = QFont()
    font.setPixelSize(max(10, int(s * 21.0 / 34.0)))
    font.setWeight(QFont.Weight.DemiBold)
    p.setFont(font)
    p.setPen(QColor("#FFFAF4"))
    p.drawText(QRectF(0, 0, s, s), Qt.AlignmentFlag.AlignCenter, "U")
    p.end()
    return QIcon(pm)


def open_pyside(start_hidden=False):
    """后端 2：PySide6 QtWebEngine + 系统托盘。关闭窗口只收进托盘，代理继续跑。"""
    from PySide6.QtCore import QTimer, QUrl, Qt
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QMainWindow, QMenu, QSystemTrayIcon
    from PySide6.QtWebEngineWidgets import QWebEngineView

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setQuitOnLastWindowClosed(False)
    app_icon = build_siu_icon()
    app.setWindowIcon(app_icon)

    class SIUWindow(QMainWindow):
        def closeEvent(self, event):
            if getattr(self, "_force_close", False) or not getattr(self, "_tray", None):
                event.accept()
                return
            event.ignore()
            self.hide()
            try:
                log("关闭按钮：窗口收进托盘，后台继续运行")
            except Exception:
                pass
            try:
                self._tray.showMessage(
                    "SIU 还在后台运行",
                    "双击托盘图标重新打开；右键托盘可退出后台。",
                    QSystemTrayIcon.Information, 2500,
                )
            except Exception:
                pass

    win = SIUWindow()
    win.setWindowTitle(APP_TITLE)
    win.setWindowIcon(app_icon)
    apply_native_icon(win)
    view = QWebEngineView()
    # 每次启动带时间戳，绕开 QtWebEngine / Service Worker 的旧壳缓存；
    # 否则代理还没起来时页面会回退到旧 HTML，后面一直不再刷新。
    view.load(QUrl(APP_URL + "?v=" + str(int(time.time()))))
    win.setCentralWidget(view)
    win.resize(WIN_WIDTH, WIN_HEIGHT)

    tray_ok = QSystemTrayIcon.isSystemTrayAvailable()
    if not tray_ok:
        # 无托盘环境：退化成普通窗口。必须关窗即退出，否则会留下无窗口、无托盘的僵尸进程。
        app.setQuitOnLastWindowClosed(True)
        win._force_close = True

    if tray_ok:
        tray = QSystemTrayIcon(app_icon, app)
        tray.setToolTip("SIU")
        menu = QMenu(win)
        act_open = QAction("打开 SIU", app)
        act_open.triggered.connect(lambda: (win.showNormal(), win.raise_(), win.activateWindow()))

        def _bring_forward():
            try:
                win.showNormal()
                win.raise_()
                win.activateWindow()
            except Exception:
                pass
            return win

        def _run_ui(js):
            _bring_forward()
            try:
                view.page().runJavaScript(js)
            except Exception:
                pass

        act_settings = QAction("打开设置", app)
        act_settings.triggered.connect(
            lambda: _run_ui("if (typeof openSettingsPanel === 'function') openSettingsPanel();"
                            "else if (typeof openProfilePanel === 'function') openProfilePanel();")
        )
        act_switch = QAction("切换账号", app)
        act_switch.triggered.connect(
            lambda: _run_ui("if (window.siuSwitchAccount) window.siuSwitchAccount();")
        )

        def _check_backend():
            healthy = False
            detail = "本地代理没有响应"
            try:
                with urllib.request.urlopen(HEALTH_URL, timeout=2) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    healthy = bool(payload.get("ok"))
                    detail = "模型 %s，密钥%s" % (
                        payload.get("model") or "未知",
                        "已配置" if payload.get("key_configured") else "未配置",
                    )
            except Exception as exc:
                detail = "本地代理不可用：%s" % str(exc)[:80]
            try:
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.information(win, "SIU 后台状态",
                                        ("后台正常\n" if healthy else "后台异常\n") + detail)
            except Exception:
                pass

        act_check = QAction("检查后台状态", app)
        act_check.triggered.connect(_check_backend)

        act_about = QAction("关于 SIU", app)
        act_about.triggered.connect(lambda: _run_ui(
            "toast('SIU · System + You · 本地版');"
        ))

        def _quit_ui_only():
            try:
                tray.hide()
            except Exception:
                pass
            app.quit()

        def _quit_all():
            stop_background()
            try:
                tray.hide()
            except Exception:
                pass
            app.quit()

        act_ui = QAction("退出界面（后台继续）", app)
        act_ui.triggered.connect(_quit_ui_only)
        act_all = QAction("退出 SIU（停止后台）", app)
        act_all.triggered.connect(_quit_all)
        menu.addAction(act_open)
        menu.addAction(act_settings)
        menu.addAction(act_switch)
        menu.addAction(act_check)
        menu.addAction(act_about)
        menu.addSeparator()
        menu.addAction(act_ui)
        menu.addAction(act_all)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: (win.showNormal(), win.raise_(), win.activateWindow())
            if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None
        )
        win._tray = tray
        tray.show()

        # ---- 后台推送：托盘自己弹，点一下就把窗口拉回来 ----
        PUSH_QUEUE_URL = "http://%s:%s/push/queue" % (PROXY_HOST, PROXY_PORT)
        TRAY_ALIVE = os.path.join(PROJECT_ROOT, "siu_tray.alive")
        PUSH_SEEN = os.path.join(PROJECT_ROOT, "siu_push_seen.json")

        def _load_seen():
            try:
                with open(PUSH_SEEN, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return set(x for x in data if isinstance(x, str)) if isinstance(data, list) else set()
            except Exception:
                return set()

        _seen = _load_seen()
        _last = {"item": None}

        def _save_seen():
            try:
                with open(PUSH_SEEN, "w", encoding="utf-8") as f:
                    json.dump(sorted(_seen)[-200:], f)
            except Exception:
                pass

        def _touch_alive():
            try:
                with open(TRAY_ALIVE, "w", encoding="utf-8") as f:
                    f.write(str(int(time.time())))
            except Exception:
                pass

        def _poll_pushes():
            _touch_alive()
            try:
                req = urllib.request.Request(PUSH_QUEUE_URL, headers={"X-SIU-Tray": "1"})
                with urllib.request.urlopen(req, timeout=3) as resp:
                    items = (json.loads(resp.read().decode("utf-8")) or {}).get("items") or []
            except Exception:
                return
            fresh = [it for it in items if isinstance(it, dict) and it.get("id") and it["id"] not in _seen]
            if not fresh:
                return
            fresh.sort(key=lambda it: it.get("ts") or 0)
            for it in fresh:
                _seen.add(it["id"])
            if len(_seen) > 400:
                _seen.clear()
                _seen.update(it["id"] for it in fresh)
            _save_seen()
            latest = fresh[-1]
            _last["item"] = latest
            board = str(latest.get("board") or "work")
            title = "SIU · " + ("Work 早报" if board == "work" else "Life 晚风")
            body = str(latest.get("text") or "").replace("\n", " ")[:170]
            try:
                tray.showMessage(title, body, QSystemTrayIcon.Information, 8000)
            except Exception:
                pass

        def _on_push_clicked():
            # 不在这里 ack：留给页面渲染成卡片，用户看过再确认，避免推送凭空消失
            _bring_forward()
            try:
                view.page().runJavaScript(
                    "if (typeof switchThread === 'function') switchThread('today');"
                )
            except Exception:
                pass
            _last["item"] = None

        tray.messageClicked.connect(_on_push_clicked)
        push_timer = QTimer(app)
        push_timer.timeout.connect(_poll_pushes)
        push_timer.start(15000)
        QTimer.singleShot(3000, _poll_pushes)

    def force_visible():
        """Qt 在部分自动启动/无控制台场景会把首窗口当成最小化；定时再拉一次。"""
        try:
            win.setWindowState(win.windowState() & ~Qt.WindowState.WindowMinimized)
            win.showNormal()
            win.raise_()
            win.activateWindow()
            hwnd = int(win.winId())
            if hwnd:
                user32 = ctypes.windll.user32
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
                user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004)
                user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    # 第二个实例唤起：只靠跨进程 ShowWindow 唤不醒 hide() 进托盘的 Qt 窗口，
    # 必须由本进程收到事件后自己 showNormal()。
    show_event = create_show_event()
    if show_event:
        def _poll_show_event():
            try:
                if ctypes.WinDLL("kernel32").WaitForSingleObject(
                        ctypes.c_void_p(show_event), 0) == 0:
                    log("收到唤起事件：把窗口从托盘还原到前台")
                    force_visible()
            except Exception:
                pass

        show_timer = QTimer(app)
        show_timer.timeout.connect(_poll_show_event)
        show_timer.start(300)
    else:
        log("唤起事件创建失败：第二个实例只能做原生 ShowWindow 兜底")

    if start_hidden and tray_ok:
        win.hide()
        log("窗口以托盘模式启动（不显示主窗口）")
    else:
        win.show()
        force_visible()
        QTimer.singleShot(0, force_visible)
        QTimer.singleShot(1200, force_visible)
        try:
            log("主窗口已显示 hwnd=%s 标题=%s" % (int(win.winId()), APP_TITLE))
        except Exception:
            pass

        def _refresh_taskbar_icon():
            try:
                win.setWindowIcon(app_icon)
                apply_native_icon(win)
            except Exception:
                pass

        # 任务栏按钮在首帧后才稳定，补两次 WM_SETICON，避免仍显示 pythonw 默认图标。
        QTimer.singleShot(300, _refresh_taskbar_icon)
        QTimer.singleShot(1600, _refresh_taskbar_icon)

    app.exec()
    return "PySide6"


def open_edge():
    """后端 3：优先 Edge 无边框 app 窗口；没有 Edge 就用系统默认浏览器打开页面。

    如果是「PySide6 缺失」降级过来的，URL 带上 #desktop-fallback，页面会显示一条
    说明条（比阻塞式弹窗更稳：不会卡住进程，也不会出现“双击没反应”）。
    """
    target = APP_URL + ("#desktop-fallback" if FALLBACK_FLAG["on"] else "")
    if not os.path.isfile(EDGE_PATH):
        import webbrowser
        if not webbrowser.open(target):
            raise RuntimeError("既没有 Edge，也无法用默认浏览器打开 %s" % APP_URL)
        log("未找到 Edge，已用系统默认浏览器打开 %s" % target)
        return "Browser"
    subprocess.Popen(
        [EDGE_PATH, "--app=" + target,
         "--window-size=%d,%d" % (WIN_WIDTH, WIN_HEIGHT)],
        cwd=PROJECT_ROOT,
        creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    return "Edge"


# ---------------------------------------------------------------- 主流程
def _backend_label(backend):
    name = getattr(backend, "__name__", "lambda")
    return {"open_pyside": "PySide6 窗口", "open_webview": "pywebview 窗口",
            "open_edge": "Edge 窗口", "lambda": "PySide6 托盘启动"}.get(name, name)


def main():
    log("=== 桌面壳启动 === 端口=%s 演示=%s 参数=%s 解释器=%s"
        % (PROXY_PORT, os.environ.get("SIU_DEMO", ""), sys.argv[1:], sys.executable))
    set_windows_app_id()
    clear_pause()
    ok, err = ensure_proxy()
    if not ok:
        log("启动中止：本地代理不可用 -> %s" % (err or ""))
        native_error("SIU 启动失败",
                     "无法连接本地代理 %s。\n%s\n%s" % (HEALTH_URL, err or "", FALLBACK_HINT))
        return 1

    if HEADLESS_TEST:
        log("SIU_LAUNCH_NO_WINDOW=1：只做代理拉起，不开窗口")
        return 0

    # GUI 单实例：已有桌面实例在跑时，把它的窗口拉到前台，本进程直接退出，避免多窗口堆叠。
    gui_handle, gui_already = acquire_gui_mutex()
    if gui_already:
        # 先发唤起事件（GUI 进程自己 showNormal，能真的从托盘还原），
        # 原生 ShowWindow 只作为老版本实例 / 事件缺失时的兜底。
        signalled = signal_show_event()
        brought = recall_existing_window()
        log("已有桌面实例在运行：唤起事件=%s 原生还原=%s，本进程退出"
            % (signalled, brought))
        return 0

    if START_IN_TRAY:
        backends = (lambda: open_pyside(start_hidden=True), open_edge)
    else:
        backends = (open_webview, open_pyside, open_edge)
    last_error = None
    missing_pyside = False
    for backend in backends:
        try:
            log("尝试后端：%s" % _backend_label(backend))
            if missing_pyside and getattr(backend, "__name__", "") == "open_edge":
                FALLBACK_FLAG["on"] = True
                log("PySide6 缺失：改为浏览器窗口，并在页面里显示提示条")
            backend()
            log("后端 %s 已接管窗口，正常退出" % _backend_label(backend))
            return 0
        except Exception as exc:  # 单后端失败 -> 自动降级
            last_error = exc
            if isinstance(exc, ImportError) and "PySide6" in str(exc):
                missing_pyside = True
            log("后端 %s 失败：%s: %s\n%s" % (
                _backend_label(backend), type(exc).__name__, exc, traceback.format_exc()))
            continue

    native_error(
        "SIU 桌面版启动失败",
        "本机没有任何可用的窗口后端（PySide6 / pywebview / Edge 均不可用）。\n"
        "最后错误：%r\n\n"
        "可以这样处理：\n"
        "1) 双击「安装桌面壳.bat」联网安装 PySide6 后再试；\n"
        "2) 或直接双击「启动SIU对话.bat」用浏览器打开。\n"
        "详细日志：%s" % (last_error, LOG_PATH))
    return 1


def guarded_main():
    """pythonw 没有控制台，任何未捕获异常都必须落日志并弹窗，不能静默退出。"""
    try:
        return main()
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001
        log("未捕获异常：%s: %s\n%s" % (type(exc).__name__, exc, traceback.format_exc()))
        native_error(
            "SIU 桌面版启动失败",
            "程序启动时出现异常，已经写入日志。\n"
            "%s: %s\n\n"
            "可以先双击「启动SIU对话.bat」用浏览器打开；"
            "想用桌面窗口请双击「安装桌面壳.bat」安装 PySide6 后再试。\n"
            "日志：%s" % (type(exc).__name__, str(exc)[:300], LOG_PATH))
        return 1


if __name__ == "__main__":
    sys.exit(guarded_main())
