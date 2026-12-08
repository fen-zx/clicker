#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""连点器。

按你设置的随机间隔，自动点击鼠标，或者自动按下一个键盘键。
可以发给当前最前面的窗口。在 Windows 上还可以指定一个窗口，
在后台给它发消息，不把它抢到前面。

这个程序只在你自己的电脑上运行：不联网，不收集数据，也不会开机自己启动。
"""

import math
import random
import sys
import threading
import time
import traceback

import background_win

try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:
    print("缺少 tkinter，窗口没法打开。")
    print("Ubuntu / Debian 请先运行：sudo apt install python3-tk")
    sys.exit(1)

try:
    from pynput import keyboard, mouse
except ImportError:
    _root = tk.Tk()
    _root.withdraw()
    messagebox.showerror(
        "连点器",
        "缺少 pynput 这个库，所以还不能连点。\n\n"
        "请关闭这个提示后，在本程序所在的文件夹里运行：\n"
        "python -m pip install -r requirements.txt\n\n"
        "Windows 也可以直接重新双击 start.bat，它会自动安装。",
    )
    sys.exit(1)


# 间隔太短会把电脑点到卡死，所以设一条安全下限。
# 20 毫秒大约是每秒 50 下，已经很快了。
MIN_INTERVAL_MS = 20
# 防止手滑填进一个特别大的数，一直空等。
MAX_INTERVAL_MS = 60 * 60 * 1000
# 用鼠标点「开始」时，先等几秒，方便把鼠标移到目标上、并点一下那个窗口。
# 指定窗口的后台模式不用这个倒计时。
COUNTDOWN_SECONDS = 3

# 窗口里的短说明。完整步骤在 README。
MINECRAFT_NOTE = (
    "切走时弹出的暂停菜单，是游戏自己打开的，连点器关不掉。\n"
    "Java 版：在世界里按 F3+P（笔记本可能要加 Fn），直到出现 “Pause on lost focus: disabled”。"
    "也可以先完全退出游戏，把 options.txt 里的 pauseOnLostFocus:true 改成 false。\n"
    "基岩版 Windows（26.10 及更新）：设置 → 通用 → 暂停，关掉「失去焦点时显示暂停菜单」。没有 F3+P。\n"
    "网易版不一定有这个开关。请用窗口化或无边框，不要独占全屏。"
    "如果没有按住，就改回「连点」。后台点击改变不了镜头。"
)

class ClickTarget(object):
    """列表里的一扇窗口。point 为 None 时点客户区正中。"""

    def __init__(self, window):
        self.window = window
        self.point = None
        self.alive = True
        self.status = ""

    def position_text(self):
        if self.point is None:
            return "位置：窗口正中"
        return "位置：%d，%d" % (self.point[0], self.point[1])

    def row_status(self, running, holding):
        if not self.alive:
            return self.status or "已停止"
        if running and holding:
            return "正在按住"
        if running:
            return "正在连点"
        return "等待开始"


MOUSE_BUTTONS = {
    "left": ("左键", mouse.Button.left),
    "right": ("右键", mouse.Button.right),
    "middle": ("中键", mouse.Button.middle),
}


# ---------------------------------------------------------------------------
# 检查用户填的间隔
# ---------------------------------------------------------------------------

def normalize_number_text(text):
    """把全角数字、中文逗号收成普通数字。

    新手用中文输入法时，很容易打出「１００」而不是「100」。
    这里帮他们转一下，免得被一句看不懂的英文报错挡住。
    """
    if text is None:
        return ""
    out = []
    for ch in str(text).strip():
        code = ord(ch)
        if 0xFF10 <= code <= 0xFF19:  # 全角 ０-９
            out.append(chr(code - 0xFF10 + ord("0")))
        elif ch in ("．", "。"):
            out.append(".")
        elif ch in (" ", "\u3000", ",", "，"):
            continue
        else:
            out.append(ch)
    return "".join(out)


def _parse_ms(text, label):
    """把一个输入框里的文字变成毫秒数。失败时返回中文原因。"""
    raw = normalize_number_text(text)
    if raw == "":
        return None, "请填写%s。" % label
    try:
        value = float(raw)
    except ValueError:
        return None, "%s要填数字，比如 100。" % label
    if math.isnan(value) or math.isinf(value):
        return None, "%s要填数字，比如 100。" % label
    if value <= 0:
        return None, "%s必须大于 0。" % label
    if value < MIN_INTERVAL_MS:
        return None, (
            "%s不能小于 %d 毫秒。太快容易把电脑点卡，请填大一点。"
            % (label, MIN_INTERVAL_MS)
        )
    if value > MAX_INTERVAL_MS:
        return None, "%s不能超过 3600000 毫秒（1 小时）。" % label
    return value, None


def validate_intervals(min_text, max_text):
    """检查最短、最长间隔。

    成功时返回 ((最短的秒, 最长的秒), None)。
    失败时返回 (None, 给用户看的中文说明)。
    """
    min_ms, err = _parse_ms(min_text, "最短间隔")
    if err:
        return None, err
    max_ms, err = _parse_ms(max_text, "最长间隔")
    if err:
        return None, err
    if min_ms > max_ms:
        return None, "最短间隔不能大于最长间隔。请把较小的数填在上面。"
    return (min_ms / 1000.0, max_ms / 1000.0), None


def _format_number(value):
    if abs(value - round(value)) < 1e-6:
        return str(int(round(value)))
    return ("%.2f" % value).rstrip("0").rstrip(".")


def format_ms(ms):
    """1000 显示成「1000 毫秒（1 秒）」，方便对照。"""
    number = _format_number(ms)
    if ms >= 1000:
        return "%s 毫秒（%s 秒）" % (number, _format_number(ms / 1000.0))
    return "%s 毫秒" % number


def _short_text(text, limit):
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text or "（没有标题）"
    return text[:limit] + "…"


def describe_interval(min_ms, max_ms):
    if abs(min_ms - max_ms) < 1e-6:
        return "每次固定等待 %s。" % format_ms(min_ms)
    return "每次随机等待 %s到 %s。" % (format_ms(min_ms), format_ms(max_ms))


# ---------------------------------------------------------------------------
# 把键盘上的键，翻译成窗口里的中文名字
# ---------------------------------------------------------------------------

def _command_key_name():
    if sys.platform == "darwin":
        return "Command"
    if sys.platform == "win32":
        return "Win"
    return "Super"


_SPECIAL_NAMES = {
    "space": "空格",
    "enter": "回车",
    "tab": "Tab",
    "esc": "Esc",
    "backspace": "退格",
    "delete": "Delete",
    "up": "上",
    "down": "下",
    "left": "左",
    "right": "右",
    "shift": "Shift",
    "shift_r": "右 Shift",
    "ctrl": "Ctrl",
    "ctrl_r": "右 Ctrl",
    "alt": "Alt",
    "alt_r": "右 Alt",
    "alt_gr": "AltGr",
    "caps_lock": "大写锁定",
    "page_up": "Page Up",
    "page_down": "Page Down",
    "home": "Home",
    "end": "End",
    "insert": "Insert",
    "menu": "菜单",
    "pause": "Pause",
    "print_screen": "Print Screen",
    "scroll_lock": "Scroll Lock",
    "num_lock": "Num Lock",
    "media_play_pause": "播放/暂停",
    "media_volume_mute": "静音",
    "media_volume_down": "音量减",
    "media_volume_up": "音量加",
    "media_previous": "上一曲",
    "media_next": "下一曲",
}

_vk_to_name = None


def _pretty_key_name(name):
    if not name:
        return "未知按键"
    if name in ("cmd", "cmd_r"):
        side = "右 " if name.endswith("_r") else ""
        return side + _command_key_name()
    if name.startswith("f") and name[1:].isdigit():
        return name.upper()
    return _SPECIAL_NAMES.get(name, name)


def _name_from_vk(vk):
    """有些键只有一个数字编号。尽量把它变回 F8、空格这种名字。"""
    global _vk_to_name
    if _vk_to_name is None:
        mapping = {}
        for member in keyboard.Key:
            value = member.value
            member_vk = getattr(value, "vk", None)
            if member_vk is not None and member_vk not in mapping:
                mapping[member_vk] = member.name
        _vk_to_name = mapping
    name = _vk_to_name.get(vk)
    if name is None:
        return None
    return _pretty_key_name(name)


def describe_key(key):
    """把 pynput 的按键对象变成给人看的短名字，例如 F8、空格、A。"""
    if key is None:
        return "未选择"
    if isinstance(key, keyboard.Key):
        return _pretty_key_name(key.name or "")
    char = getattr(key, "char", None)
    if char and char.isprintable():
        if len(char) == 1 and char.isalpha():
            return char.upper()
        return char
    vk = getattr(key, "vk", None)
    if vk is not None:
        named = _name_from_vk(vk)
        if named:
            return named
    return "未知按键"


def is_plain_character(key):
    """是不是普通可打印字符（比如字母 A）。这种键当全局快捷键容易误触。"""
    char = getattr(key, "char", None)
    return bool(char) and len(char) == 1 and char.isprintable() and not char.isspace()


def _char_of(key):
    if key is None:
        return None
    char = getattr(key, "char", None)
    if char:
        return char.lower()
    value = getattr(key, "value", None)
    char = getattr(value, "char", None)
    if char:
        return char.lower()
    return None


def _vk_of(key):
    if key is None:
        return None
    vk = getattr(key, "vk", None)
    if vk is None:
        value = getattr(key, "value", None)
        vk = getattr(value, "vk", None)
    return vk


def keys_match(a, b):
    """两个按键是不是同一个。

    系统有时把 F8 报成「特殊键」，有时只给一个数字编号。
    这里两种都认，避免快捷键对不上。
    """
    if a is None or b is None:
        return False
    if a == b:
        return True
    char_a = _char_of(a)
    char_b = _char_of(b)
    if char_a and char_b:
        return char_a == char_b
    vk_a = _vk_of(a)
    vk_b = _vk_of(b)
    if vk_a is not None and vk_a == vk_b:
        return True
    return False


def is_escape(key):
    if key is None:
        return False
    if key == keyboard.Key.esc or getattr(key, "name", None) == "esc":
        return True
    return keys_match(key, keyboard.Key.esc)


# ---------------------------------------------------------------------------
# 真正去连点的循环。它不碰窗口，所以可以放在后台线程里。
# ---------------------------------------------------------------------------

def click_loop(stop_event, min_seconds, max_seconds, action, on_click):
    """反复执行 action，直到 stop_event 被设置。

    每成功一次就调用 on_click()。
    然后在 min_seconds 和 max_seconds 之间随机等一会儿。
    等待用的是 stop_event.wait：一收到停止信号就立刻返回，不用等完这一轮。
    action 若出错，异常会原样抛出，由调用方告诉用户。
    """
    while not stop_event.is_set():
        action()
        on_click()
        delay = random.uniform(min_seconds, max_seconds)
        if stop_event.wait(delay):
            return


def hold_loop(stop_event, press, release, ensure_open):
    """按住不放，直到停止。停止时一定会尝试松开，避免游戏里的键一直按着。"""
    pressed = False
    try:
        press()
        pressed = True
        while not stop_event.is_set():
            ensure_open()
            if stop_event.wait(0.3):
                break
    finally:
        if pressed:
            release()


def build_action(mode, mouse_button, key):
    """做一个「点一下」的函数。鼠标或键盘由 mode 决定。"""
    if mode == "mouse":
        try:
            _label, button = MOUSE_BUTTONS[mouse_button]
        except KeyError:
            raise ValueError("请选择左键、右键或中键。")
        controller = mouse.Controller()

        def action():
            controller.press(button)
            # 无论中途出什么错，都尽量把按键松开，避免一直按住。
            controller.release(button)

        return action

    if key is None:
        raise ValueError("还没有选择要连按的键。")
    controller = keyboard.Controller()

    def action():
        controller.press(key)
        controller.release(key)

    return action


def explain_runtime_error(exc):
    """把英文异常换成新手能看懂的话。技术细节仍会打印在黑色窗口里。"""
    raw = str(exc).strip()
    lower = raw.lower()
    if "not trusted" in lower or "accessibility" in lower or "axerror" in lower:
        return (
            "系统还不允许这个程序控制鼠标和键盘。"
            "请打开「系统设置 → 隐私与安全性 → 辅助功能」，"
            "把终端或 Python 勾上，然后重新打开本程序。"
        )
    if "display" in lower or "xlib" in lower or "connection refused" in lower:
        return (
            "没有连上桌面，发不出点击。请在电脑的图形桌面里打开本程序。"
            "Linux 如果登录的是 Wayland，请改用 X11（登录界面选 Ubuntu on Xorg）再试。"
        )
    if raw:
        return "连点失败：" + raw
    return "连点失败：" + exc.__class__.__name__


def pick_font(root):
    """挑一个这台电脑上有的中文字体。没有的话就用系统默认字体。"""
    try:
        import tkinter.font as tkfont

        families = set(tkfont.families(root))
    except Exception:
        return "TkDefaultFont"
    for name in (
        "Microsoft YaHei UI",
        "Microsoft YaHei",
        "PingFang SC",
        "Hiragino Sans GB",
        "Noto Sans CJK SC",
        "Source Han Sans SC",
        "WenQuanYi Micro Hei",
        "WenQuanYi Zen Hei",
        "Droid Sans Fallback",
        "Arial Unicode MS",
    ):
        if name in families:
            return name
    return "TkDefaultFont"


class AutoClickerApp(object):
    """窗口、按钮，以及后台那条连点线程，都放在这个类里。"""

    def __init__(self, root):
        self.root = root
        self.font = pick_font(root)
        self.use_dialogs = True

        self.running = False
        self.click_count = 0
        self._run_token = 0
        self._stop_event = threading.Event()
        self._worker = None

        # 默认连点鼠标左键，快捷键是 F8。这样打开就能用，不用先学着设。
        self.target_key = None
        self.target_name = "还没选"
        self.hotkey_key = keyboard.Key.f8
        self.hotkey_name = "F8"
        self.hotkey_is_char = False
        self._hotkey_held = False
        self._awaiting_key = None  # "target"、"hotkey"，或者 None
        self._awaiting_seen = False
        self._alert_open = False
        self.listener = None
        # 后台可以同时点多扇窗口。每扇自己记一个位置。
        self.targets = []
        self._point_target = None
        self._pick_mode = None
        self._pick_listener = None
        self._sender = None
        self._holding = False
        self._hold_started = None

        self._build_ui()
        self._refresh_interval_hint()
        self._refresh_hotkey_text()
        self._sync_controls()
        self._place_window()
        self._start_listener()
        self._pump_count()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ----- 界面 -----

    def _build_ui(self):
        root = self.root
        root.title("连点器 — 已停止")
        root.configure(bg="#f4f6f8")
        root.minsize(500, 520)
        # 让弹出的错误框也尽量用中文字体。
        root.option_add("*Dialog.msg.font", (self.font, 12))
        root.option_add("*Dialog.msg.wrapLength", "420")

        header = tk.Frame(root, bg="#173f5f")
        header.pack(fill="x")
        self.header = header
        tk.Label(
            header,
            text="连点器",
            bg="#173f5f",
            fg="white",
            font=(self.font, 20, "bold"),
        ).pack(anchor="w", padx=18, pady=(10, 0))
        tk.Label(
            header,
            text="按随机间隔连点。Windows 上可以同时点好几扇窗口。",
            bg="#173f5f",
            fg="#d6e4f0",
            font=(self.font, 11),
        ).pack(anchor="w", padx=18, pady=(2, 10))

        # 上面的设置可以滚动，开始和停止始终留在窗口底部。
        scroll_wrap = tk.Frame(root, bg="#f4f6f8")
        self.bottom = tk.Frame(root, bg="#f4f6f8")
        self.bottom.pack(side="bottom", fill="x")
        scroll_wrap.pack(side="top", fill="both", expand=True)
        self.canvas = tk.Canvas(
            scroll_wrap, bg="#f4f6f8", highlightthickness=0, borderwidth=0
        )
        scrollbar = tk.Scrollbar(scroll_wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        body = tk.Frame(self.canvas, bg="#f4f6f8", padx=16, pady=6)
        self.body = body
        self._canvas_window = self.canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)

        self.mode = tk.StringVar(value="mouse")
        self.mouse_button = tk.StringVar(value="left")
        self.min_var = tk.StringVar(value="100")
        self.max_var = tk.StringVar(value="300")
        self.target_var = tk.StringVar(value="当前要连按的键：还没选")
        self.interval_hint_var = tk.StringVar()
        self.hotkey_value_var = tk.StringVar(value="F8")
        self.hotkey_hint_var = tk.StringVar()
        self.error_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="已停止")
        self.count_var = tk.StringVar(value="已连点：0 次")

        self.min_var.trace_add("write", lambda *_: self._refresh_interval_hint())
        self.max_var.trace_add("write", lambda *_: self._refresh_interval_hint())

        target_card = self._card(
            body,
            "1. 连按什么",
            "选鼠标或键盘。间隔、快捷键，以及连点还是按住，所有窗口一起用。",
        )
        mode_row = tk.Frame(target_card, bg="white")
        mode_row.pack(fill="x")
        self.mouse_mode_btn = self._radio(mode_row, "鼠标按键", self.mode, "mouse")
        self.mouse_mode_btn.pack(side="left")
        self.key_mode_btn = self._radio(mode_row, "键盘按键", self.mode, "keyboard")
        self.key_mode_btn.pack(side="left", padx=(16, 0))

        mouse_row = tk.Frame(target_card, bg="white")
        mouse_row.pack(fill="x", pady=(8, 0))
        tk.Label(
            mouse_row, text="哪个键", bg="white", fg="#5c6770", font=(self.font, 11)
        ).pack(side="left")
        self.mouse_radios = []
        for value, (label, _button) in MOUSE_BUTTONS.items():
            radio = self._radio(mouse_row, label, self.mouse_button, value)
            radio.pack(side="left", padx=(10, 0))
            self.mouse_radios.append(radio)

        key_row = tk.Frame(target_card, bg="white")
        key_row.pack(fill="x", pady=(8, 0))
        self.capture_target_btn = self._small_button(
            key_row, "选一个键", lambda: self._begin_capture("target")
        )
        self.capture_target_btn.pack(side="left")
        tk.Label(
            key_row,
            textvariable=self.target_var,
            bg="white",
            fg="#1c2830",
            font=(self.font, 12),
        ).pack(side="left", padx=(10, 0))

        interval_card = self._card(
            body,
            "2. 每次间隔多久",
            "每一次都在最短和最长之间随机等一等，不会总是同一个速度。",
        )
        self.min_entry = self._interval_row(interval_card, "最短", self.min_var)
        self.max_entry = self._interval_row(interval_card, "最长", self.max_var)
        tk.Label(
            interval_card,
            textvariable=self.interval_hint_var,
            bg="white",
            fg="#5c6770",
            font=(self.font, 11),
            justify="left",
            anchor="w",
            wraplength=460,
        ).pack(fill="x", pady=(6, 0))

        self._build_delivery_card(body)

        # 平时不占位置。出错时再插到按钮上面，避免一打开就空出一大块。
        self.error_label = tk.Label(
            self.bottom,
            textvariable=self.error_var,
            bg="#f4f6f8",
            fg="#c0392b",
            font=(self.font, 11),
            justify="left",
            anchor="w",
            wraplength=460,
        )
        self.buttons = tk.Frame(self.bottom, bg="#f4f6f8")
        self.buttons.pack(fill="x", padx=16, pady=(6, 0))
        buttons = self.buttons
        self.start_btn = tk.Button(
            buttons,
            text="开始",
            command=self.start_from_button,
            bg="#1f8a3b",
            fg="white",
            activebackground="#187233",
            activeforeground="white",
            disabledforeground="#245c38",
            font=(self.font, 14, "bold"),
            relief="flat",
            padx=18,
            pady=8,
            cursor="hand2",
        )
        self.start_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self.stop_btn = tk.Button(
            buttons,
            text="停止",
            command=self.stop,
            bg="#e0c4c1",
            fg="white",
            activebackground="#a93226",
            activeforeground="white",
            disabledforeground="#7a403c",
            font=(self.font, 14, "bold"),
            relief="flat",
            padx=18,
            pady=8,
            cursor="hand2",
            state="disabled",
        )
        self.stop_btn.pack(side="left", expand=True, fill="x", padx=(6, 0))

        status_card = tk.Frame(
            self.bottom,
            bg="white",
            highlightbackground="#d5dde5",
            highlightthickness=1,
            padx=12,
            pady=8,
        )
        status_card.pack(fill="x", padx=16, pady=(6, 8))
        status_row = tk.Frame(status_card, bg="white")
        status_row.pack(fill="x")
        self.dot = tk.Label(
            status_row, text="●", bg="white", fg="#98a2ab", font=(self.font, 14)
        )
        self.dot.pack(side="left")
        self.status_label = tk.Label(
            status_row,
            textvariable=self.status_var,
            bg="white",
            fg="#5c6770",
            font=(self.font, 13, "bold"),
        )
        self.status_label.pack(side="left", padx=(6, 0))
        # 从右往左排：改快捷键、键名、文字。这样快捷键始终露在窗口底部。
        self.capture_hotkey_btn = self._small_button(
            status_row, "改快捷键", lambda: self._begin_capture("hotkey")
        )
        self.capture_hotkey_btn.pack(side="right")
        tk.Label(
            status_row,
            textvariable=self.hotkey_value_var,
            bg="white",
            fg="#173f5f",
            font=(self.font, 14, "bold"),
        ).pack(side="right", padx=(0, 8))
        tk.Label(
            status_row, text="快捷键", bg="white", fg="#5c6770", font=(self.font, 11)
        ).pack(side="right")
        tk.Label(
            status_card,
            textvariable=self.count_var,
            bg="white",
            fg="#1c2830",
            font=(self.font, 12),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))
        tk.Label(
            status_card,
            textvariable=self.hotkey_hint_var,
            bg="white",
            fg="#5c6770",
            font=(self.font, 10),
            justify="left",
            anchor="w",
            wraplength=460,
        ).pack(fill="x", pady=(4, 0))

    def _build_delivery_card(self, body):
        self.delivery = tk.StringVar(value="front")
        self.repeat_style = tk.StringVar(value="click")
        self.delivery_hint_var = tk.StringVar()
        self._row_refresh_pending = False

        card = self._card(
            body,
            "3. 发给哪个窗口",
            "最前面的窗口只点一个。Windows 上可以改成后台，同时点好几扇，而且不会把它们抢到前面。",
        )
        row = tk.Frame(card, bg="white")
        row.pack(fill="x")
        self.front_delivery_btn = self._radio(row, "当前最前面的窗口", self.delivery, "front")
        self.front_delivery_btn.pack(anchor="w")
        self.back_delivery_btn = self._radio(row, "指定窗口（可多选，后台连点）", self.delivery, "background")
        self.back_delivery_btn.pack(anchor="w", pady=(2, 0))
        if not background_win.SUPPORTED:
            self.back_delivery_btn.configure(state="disabled")
        tk.Label(
            card,
            textvariable=self.delivery_hint_var,
            bg="white",
            fg="#5c6770",
            font=(self.font, 11),
            justify="left",
            anchor="w",
            wraplength=460,
        ).pack(fill="x", pady=(6, 0))

        self.back_panel = tk.Frame(card, bg="white")
        tk.Label(
            self.back_panel,
            text="先添加窗口。同一个窗口不会加两次。每个窗口默认点正中，也可以单独记下位置。",
            bg="white",
            fg="#5c6770",
            font=(self.font, 10),
            justify="left",
            anchor="w",
            wraplength=460,
        ).pack(fill="x", pady=(8, 0))
        pick_row = tk.Frame(self.back_panel, bg="white")
        pick_row.pack(fill="x", pady=(6, 0))
        self.pick_window_btn = self._small_button(pick_row, "在窗口上点一下", self._begin_window_pick)
        self.pick_window_btn.pack(side="left")
        self.list_window_btn = self._small_button(pick_row, "从列表里添加", self._open_window_list)
        self.list_window_btn.pack(side="left", padx=(8, 0))

        self.window_list = tk.Frame(self.back_panel, bg="white")
        self.window_list.pack(fill="x", pady=(8, 0))

        style_row = tk.Frame(self.back_panel, bg="white")
        style_row.pack(fill="x", pady=(8, 0))
        self.click_style_btn = self._radio(style_row, "一下一下地点", self.repeat_style, "click")
        self.click_style_btn.pack(side="left")
        self.hold_style_btn = self._radio(style_row, "按住不放", self.repeat_style, "hold")
        self.hold_style_btn.pack(side="left", padx=(12, 0))
        tk.Label(
            self.back_panel,
            text="连点还是按住，所有窗口一起生效。按住适合挖矿；如果一按就松开，请改回连点。后台改变不了镜头。",
            bg="white",
            fg="#5c6770",
            font=(self.font, 10),
            justify="left",
            anchor="w",
            wraplength=460,
        ).pack(fill="x", pady=(4, 0))

        note = tk.Frame(self.back_panel, bg="#fff8e8", padx=8, pady=6)
        note.pack(fill="x", pady=(8, 0))
        tk.Label(
            note,
            text=MINECRAFT_NOTE,
            bg="#fff8e8",
            fg="#6b5420",
            font=(self.font, 10),
            justify="left",
            anchor="w",
            wraplength=440,
        ).pack(fill="x")

    def _reveal_background_panel(self):
        if not self.back_panel.winfo_ismapped():
            return
        self.root.update_idletasks()
        total = max(1, self.body.winfo_reqheight())
        y = self.back_panel.winfo_rooty() - self.body.winfo_rooty()
        self.canvas.yview_moveto(min(1.0, max(0.0, (y - 8) / float(total))))

    def _on_body_configure(self, _event):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self._canvas_window, width=event.width)

    def _on_wheel(self, event):
        if getattr(event, "delta", 0):
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
        elif getattr(event, "num", None) == 4:
            self.canvas.yview_scroll(-3, "units")
        elif getattr(event, "num", None) == 5:
            self.canvas.yview_scroll(3, "units")

    def _bind_wheel(self, _event):
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)
        self.canvas.bind_all("<Button-4>", self._on_wheel)
        self.canvas.bind_all("<Button-5>", self._on_wheel)

    def _unbind_wheel(self, _event):
        self.canvas.unbind_all("<MouseWheel>")
        self.canvas.unbind_all("<Button-4>")
        self.canvas.unbind_all("<Button-5>")

    def _card(self, parent, title, hint=""):
        head = tk.Frame(parent, bg="#f4f6f8")
        head.pack(fill="x", pady=(12, 4))
        tk.Label(
            head,
            text=title,
            bg="#f4f6f8",
            fg="#173f5f",
            font=(self.font, 13, "bold"),
            anchor="w",
        ).pack(fill="x")
        if hint:
            tk.Label(
                head,
                text=hint,
                bg="#f4f6f8",
                fg="#5c6770",
                font=(self.font, 10),
                justify="left",
                anchor="w",
                wraplength=480,
            ).pack(fill="x", pady=(1, 0))
        box = tk.Frame(
            parent,
            bg="white",
            highlightbackground="#d7e0ea",
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        box.pack(fill="x")
        return box

    def _radio(self, parent, text, variable, value):
        return tk.Radiobutton(
            parent,
            text=text,
            variable=variable,
            value=value,
            command=self._sync_controls,
            bg="white",
            activebackground="white",
            fg="#1c2830",
            selectcolor="#1f8a3b",
            font=(self.font, 12),
            anchor="w",
            highlightthickness=0,
        )

    def _small_button(self, parent, text, command):
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg="#e8eef4",
            fg="#173f5f",
            activebackground="#d5e2ee",
            activeforeground="#173f5f",
            disabledforeground="#90a0aa",
            relief="flat",
            padx=10,
            pady=4,
            font=(self.font, 11),
            cursor="hand2",
        )

    def _interval_row(self, parent, label, variable):
        row = tk.Frame(parent, bg="white")
        row.pack(fill="x", pady=3)
        tk.Label(
            row, text=label, bg="white", fg="#1c2830", font=(self.font, 12), width=4, anchor="w"
        ).pack(side="left")
        entry = tk.Entry(
            row,
            textvariable=variable,
            width=8,
            font=(self.font, 14),
            relief="solid",
            borderwidth=1,
            justify="center",
        )
        entry.pack(side="left", padx=(8, 8))
        entry.bind("<FocusIn>", self._select_entry)
        tk.Label(
            row, text="毫秒", bg="white", fg="#1c2830", font=(self.font, 12)
        ).pack(side="left")
        return entry

    def _select_entry(self, event):
        # 点进输入框时选中原来的数字，直接打字就能覆盖，不用先删。
        event.widget.after(1, lambda w=event.widget: w.select_range(0, "end"))

    def _content_size(self):
        """窗口被 geometry 定过尺寸后，根窗口自己的 reqheight 不会再变。

        所以改用里面两块内容的高度来决定窗口该多高，避免多出来的红字把底部裁掉。
        """
        self.root.update_idletasks()
        width = max(520, self.body.winfo_reqwidth() + 28, self.header.winfo_reqwidth())
        height = (
            self.header.winfo_reqheight()
            + self.body.winfo_reqheight()
            + self.bottom.winfo_reqheight()
            + 4
        )
        return width, height

    def _place_window(self):
        width, height = self._content_size()
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        height = min(height, max(520, screen_h - 80))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 6)
        self.root.geometry("%dx%d+%d+%d" % (width, height, x, y))

    def _refresh_interval_hint(self):
        style = getattr(self, "repeat_style", None)
        delivery = getattr(self, "delivery", None)
        if (
            style is not None
            and delivery is not None
            and delivery.get() == "background"
            and style.get() == "hold"
        ):
            self.interval_hint_var.set("按住不放时不用间隔。点「停止」或按快捷键才会松开。")
            return
        pair, err = validate_intervals(self.min_var.get(), self.max_var.get())
        if err or not pair:
            self.interval_hint_var.set(
                "每次会在这两个时间之间随机等一等。1000 毫秒 = 1 秒。不能小于 %d 毫秒。"
                % MIN_INTERVAL_MS
            )
            return
        self.interval_hint_var.set(
            describe_interval(pair[0] * 1000.0, pair[1] * 1000.0) + " 1000 毫秒 = 1 秒。"
        )

    def _refresh_hotkey_text(self):
        name = self.hotkey_name
        self.hotkey_value_var.set(name)
        warning = ""
        if self.hotkey_is_char:
            warning = "普通字母打字时容易误触，更建议用 F8 这种功能键。"
        extra = (" " + warning) if warning else ""
        delivery = getattr(self, "delivery", None)
        if delivery is not None and delivery.get() == "background":
            second = "指定窗口时马上开始，不会把窗口抢到前面。"
        else:
            second = "点「开始」会先倒计时 %d 秒。" % COUNTDOWN_SECONDS
        self.hotkey_hint_var.set("按 %s 开始或停止，再按一次就停。%s%s" % (name, second, extra))

    def _sync_controls(self):
        locked = self.running
        mouse_on = self.mode.get() == "mouse" and not locked
        key_on = self.mode.get() == "keyboard" and not locked
        for radio in self.mouse_radios:
            radio.configure(state="normal" if mouse_on else "disabled")
        self.mouse_mode_btn.configure(state="disabled" if locked else "normal")
        self.key_mode_btn.configure(state="disabled" if locked else "normal")

        if self._awaiting_key == "target":
            self.capture_target_btn.configure(text="请按键…（Esc 取消）", state="disabled")
        else:
            self.capture_target_btn.configure(
                text="选一个键", state="normal" if key_on else "disabled"
            )
        if self._awaiting_key == "hotkey":
            self.capture_hotkey_btn.configure(text="请按键…（Esc 取消）", state="disabled")
        else:
            self.capture_hotkey_btn.configure(
                text="改快捷键", state="disabled" if locked else "normal"
            )

        entry_state = "disabled" if locked else "normal"
        self.min_entry.configure(state=entry_state)
        self.max_entry.configure(state=entry_state)
        if self.mode.get() == "mouse":
            self.target_var.set("现在连的是鼠标，不用选键盘")
        else:
            self.target_var.set("当前要连按的键：%s" % self.target_name)

        self.front_delivery_btn.configure(state="disabled" if locked else "normal")
        if background_win.SUPPORTED:
            self.back_delivery_btn.configure(state="disabled" if locked else "normal")
        else:
            self.back_delivery_btn.configure(state="disabled")
            if self.delivery.get() == "background":
                self.delivery.set("front")

        background = self.delivery.get() == "background" and background_win.SUPPORTED
        show_panel = background and not self.back_panel.winfo_ismapped()
        if show_panel:
            self.back_panel.pack(fill="x", pady=(8, 0))
            self.root.after(30, self._reveal_background_panel)
        elif not background and self.back_panel.winfo_ismapped():
            self.back_panel.pack_forget()

        if not background_win.SUPPORTED:
            self.delivery_hint_var.set("后台指定窗口只能在 Windows 上用。这里仍然点当前最前面的窗口。")
        elif background:
            self.delivery_hint_var.set(
                "已添加 %d 个窗口。开始后一起点，不会把它们抢到前面。某个窗口关掉时，只停那一个。"
                % len(self.targets)
            )
        else:
            self.delivery_hint_var.set("连点发给最前面的窗口。点「开始」后有 %d 秒，用来切过去。" % COUNTDOWN_SECONDS)

        can_edit = background and not locked and not self._pick_mode
        pick_state = "normal" if can_edit else "disabled"
        if self._pick_mode == "window":
            self.pick_window_btn.configure(text="请点要添加的窗口…（Esc 取消）", state="disabled")
        else:
            self.pick_window_btn.configure(text="在窗口上点一下", state=pick_state)
        self.list_window_btn.configure(state=pick_state)

        mouse_hold = can_edit and self.mode.get() == "mouse"
        self.click_style_btn.configure(state="normal" if can_edit else "disabled")
        self.hold_style_btn.configure(state="normal" if mouse_hold else "disabled")
        if self.repeat_style.get() == "hold" and self.mode.get() != "mouse":
            self.repeat_style.set("click")

        self._refresh_window_rows()
        self._refresh_hotkey_text()
        self._refresh_interval_hint()

    def _refresh_window_rows(self):
        if not hasattr(self, "window_list") or self._row_refresh_pending:
            return
        self._row_refresh_pending = True
        self.root.after_idle(self._refresh_window_rows_now)

    def _refresh_window_rows_now(self):
        self._row_refresh_pending = False
        if not hasattr(self, "window_list"):
            return
        try:
            if not self.window_list.winfo_exists():
                return
        except tk.TclError:
            return
        for child in self.window_list.winfo_children():
            child.destroy()
        if not self.targets:
            tk.Label(
                self.window_list,
                text="还没有窗口。打开游戏后，点上面的按钮添加。可以添加好几个。",
                bg="#f4f7fb",
                fg="#5c6770",
                font=(self.font, 11),
                justify="left",
                anchor="w",
                wraplength=440,
                padx=10,
                pady=10,
            ).pack(fill="x")
            return
        locked = self.running or bool(self._pick_mode)
        for item in self.targets:
            row = tk.Frame(self.window_list, bg="#f4f7fb", padx=8, pady=6)
            row.pack(fill="x", pady=(0, 6))
            text_col = tk.Frame(row, bg="#f4f7fb")
            text_col.pack(side="left", fill="x", expand=True)
            tk.Label(
                text_col,
                text=_short_text(item.window.title, 26),
                bg="#f4f7fb",
                fg="#1c2830",
                font=(self.font, 12, "bold"),
                anchor="w",
            ).pack(fill="x")
            status = item.row_status(self.running, self._holding)
            status_color = "#1f8a3b" if item.alive and self.running else "#5c6770"
            if not item.alive:
                status_color = "#c0392b"
            tk.Label(
                text_col,
                text="%s    %s" % (item.position_text(), status),
                bg="#f4f7fb",
                fg=status_color,
                font=(self.font, 10),
                anchor="w",
            ).pack(fill="x", pady=(2, 0))
            tk.Button(
                row,
                text="移除",
                command=lambda current=item: self._remove_target(current),
                state="disabled" if locked else "normal",
                bg="#f4f7fb",
                fg="#c0392b",
                activeforeground="#a93226",
                disabledforeground="#c9b4b2",
                relief="flat",
                font=(self.font, 10),
                cursor="hand2",
            ).pack(side="right")
            tk.Button(
                row,
                text="记下位置",
                command=lambda current=item: self._begin_point_pick(current),
                state="disabled" if locked or not item.alive else "normal",
                bg="#e8eef4",
                fg="#173f5f",
                disabledforeground="#90a0aa",
                relief="flat",
                font=(self.font, 10),
                padx=6,
                cursor="hand2",
            ).pack(side="right", padx=(0, 4))

    def _set_status(self, text, color):
        self.status_var.set(text)
        self.status_label.configure(fg=color)
        self.dot.configure(fg=color)

    def _clear_error(self):
        self._show_error_line("")

    def _show_error_line(self, text):
        self.error_var.set(text)
        if text:
            if not self.error_label.winfo_ismapped():
                self.error_label.pack(fill="x", pady=(8, 0), before=self.buttons)
        elif self.error_label.winfo_ismapped():
            self.error_label.pack_forget()
        self._fit_window()

    def _fit_window(self):
        """内容变高（比如多了一行红字）时，把窗口撑开，避免字被裁掉。"""
        try:
            if not self.root.winfo_viewable():
                return
        except tk.TclError:
            return
        self.root.update_idletasks()
        screen_h = self.root.winfo_screenheight()
        max_h = max(560, screen_h - 80)
        # 中间是滚动区。出错时只把窗口加高到能放下底部的红字，不要拉成整页那么高。
        min_h = self.header.winfo_reqheight() + self.bottom.winfo_reqheight() + 120
        height = min(max(self.root.winfo_height(), min_h), max_h)
        width = max(520, self.root.winfo_width())
        self.root.geometry("%dx%d" % (width, height))

    def _alert(self, text):
        """红色字留在窗口上，再弹一个框，避免用户没看见。"""
        self._show_error_line(text)
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(400, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass
        if self.use_dialogs and not self._alert_open:
            self._alert_open = True
            try:
                messagebox.showerror("请看一下", text, parent=self.root)
            finally:
                self._alert_open = False

    # ----- 全局快捷键 -----

    def _start_listener(self):
        """监听全键盘。窗口在后台时，F8 也收得到。"""
        try:
            self.listener = keyboard.Listener(
                on_press=self._on_press, on_release=self._on_release
            )
            self.listener.start()
            try:
                self.hotkey_key = self.listener.canonical(keyboard.Key.f8)
            except Exception:
                self.hotkey_key = keyboard.Key.f8
            self.root.after(400, self._check_listener)
        except Exception as exc:
            self.listener = None
            traceback.print_exc()
            self._show_listener_error(exc)

    def _check_listener(self):
        listener = self.listener
        if listener is not None and not getattr(listener, "running", True):
            self._show_listener_error(RuntimeError("listener stopped"))

    def _show_listener_error(self, exc):
        print("快捷键监听失败：", exc)
        print("macOS 请到「系统设置 → 隐私与安全性 → 辅助功能」允许终端或 Python。")
        print("Linux 请用 X11 桌面（登录时选 Ubuntu on Xorg），不要用 Wayland。")
        if self.error_var.get():
            return
        self._show_error_line(
            "全局快捷键没能启动。macOS 请允许辅助功能，Linux 请改用 X11。"
            "窗口上的「开始」和「停止」仍可使用。"
        )

    def _on_press(self, key):
        try:
            if key is None:
                return
            if self._pick_mode and is_escape(key):
                self.root.after(0, self._cancel_pick)
                return
            if self._awaiting_key:
                if self._awaiting_seen:
                    return
                self._awaiting_seen = True
                which = self._awaiting_key
                self.root.after(0, lambda k=key, w=which: self._apply_captured(w, k))
                return
            if self._is_hotkey(key):
                # 按住不放时系统会连着报很多次。只认第一次，松开后才能再按。
                if self._hotkey_held:
                    return
                self._hotkey_held = True
                self.root.after(0, self.toggle)
        except Exception:
            traceback.print_exc()

    def _on_release(self, key):
        try:
            if self._is_hotkey(key):
                self._hotkey_held = False
        except Exception:
            traceback.print_exc()

    def _is_hotkey(self, key):
        current = key
        if self.listener is not None:
            try:
                current = self.listener.canonical(key)
            except Exception:
                current = key
        return keys_match(current, self.hotkey_key) or keys_match(key, self.hotkey_key)

    def _begin_capture(self, which):
        if self.running:
            return
        self._awaiting_key = which
        self._awaiting_seen = False
        self._clear_error()
        if which == "target":
            self._set_status("请按下一个键… 按 Esc 取消", "#1a5276")
            self.root.title("连点器 — 等待按键")
        else:
            self._set_status("请按新的快捷键… 按 Esc 取消", "#1a5276")
            self.root.title("连点器 — 等待快捷键")
        self._sync_controls()
        try:
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            pass

    def _apply_captured(self, which, key):
        if self._awaiting_key != which:
            return
        self._awaiting_key = None
        self._awaiting_seen = False
        if is_escape(key):
            self._sync_controls()
            self._set_status("已取消", "#5c6770")
            self.root.after(900, self._restore_idle_status)
            return
        name = describe_key(key)
        if which == "target":
            self.target_key = key
            self.target_name = name
            self.target_var.set("当前要连按的键：%s" % name)
        else:
            try:
                if self.listener is not None:
                    self.hotkey_key = self.listener.canonical(key)
                else:
                    self.hotkey_key = key
            except Exception:
                self.hotkey_key = key
            self.hotkey_name = name
            self.hotkey_is_char = is_plain_character(key)
            self._hotkey_held = False
            self._refresh_hotkey_text()
        self._sync_controls()
        self._restore_idle_status()

    def _restore_idle_status(self):
        if self.running or self._awaiting_key:
            return
        self._set_status("已停止", "#5c6770")
        self.root.title("连点器 — 已停止")

    # ----- 开始 / 停止 -----

    def _our_hwnd(self):
        if not background_win.SUPPORTED:
            return 0
        try:
            self.root.update_idletasks()
            return int(self.root.winfo_id())
        except Exception:
            return 0

    def _same_as_listed(self, info):
        for item in self.targets:
            if background_win.windows_same(item.window, info):
                return item
        return None

    def _add_target(self, info):
        existing = self._same_as_listed(info)
        if existing is not None:
            self._alert("「%s」已经在列表里了，不会重复添加。" % _short_text(info.title, 20))
            return False
        self.targets.append(ClickTarget(info))
        self._clear_error()
        self._refresh_window_rows()
        return True

    def _remove_target(self, item):
        if self.running:
            return
        self.targets = [one for one in self.targets if one is not item]
        if self._point_target is item:
            self._point_target = None
        self._sync_controls()

    def _begin_window_pick(self):
        if self.running or not background_win.SUPPORTED:
            return
        self._pick_mode = "window"
        self._point_target = None
        self._set_status("请在要添加的窗口上点一下。每点一次加一个。按 Esc 取消。", "#1a5276")
        self.root.title("连点器 — 添加窗口")
        self._sync_controls()
        self._arm_pick_listener()

    def _begin_point_pick(self, item):
        if self.running or item is None or not item.alive:
            return
        self._pick_mode = "point"
        self._point_target = item
        self._set_status(
            "请在「%s」里面点一下。按 Esc 取消。" % _short_text(item.window.title, 16),
            "#1a5276",
        )
        self.root.title("连点器 — 记下位置")
        self._sync_controls()
        self._arm_pick_listener()

    def _arm_pick_listener(self):
        self._stop_pick_listener()
        self._pick_listener = mouse.Listener(on_click=self._on_pick_click)
        self._pick_listener.start()

    def _stop_pick_listener(self):
        listener = self._pick_listener
        self._pick_listener = None
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass

    def _cancel_pick(self):
        self._pick_mode = None
        self._stop_pick_listener()
        self._sync_controls()
        self._set_status("已取消", "#5c6770")
        self.root.after(700, self._restore_idle_status)

    def _on_pick_click(self, x, y, _button, pressed):
        if not pressed or not self._pick_mode:
            return
        mode = self._pick_mode
        pos = None
        try:
            pos = background_win.cursor_pos()
        except Exception:
            pos = None
        if not pos:
            pos = (x, y)
        # 返回 False 会让这次监听自己停掉。不要在这条线程里调用 stop()，容易卡死。
        self.root.after(0, lambda p=pos, m=mode: self._finish_pick(m, p[0], p[1]))
        return False

    def _finish_pick(self, mode, x, y):
        self._pick_listener = None
        if self._pick_mode != mode:
            return
        try:
            kind, info = background_win.window_at_screen_point(x, y, self._our_hwnd())
        except background_win.BackgroundError as exc:
            self._pick_mode = None
            self._sync_controls()
            self._alert(exc.user_message)
            return
        if kind != "ok" or info is None:
            if kind == "self":
                self._set_status("点到了本程序。请点游戏窗口，按 Esc 取消。", "#1a5276")
            else:
                self._set_status("那里没有窗口。请点游戏画面，按 Esc 取消。", "#1a5276")
            self._arm_pick_listener()
            return
        if mode == "window":
            added = self._add_target(info)
            self._pick_mode = None
            self._sync_controls()
            if added:
                self._set_status("已添加「%s」。还可以继续添加。" % _short_text(info.title, 16), "#1f8a3b")
                self.root.after(1200, self._restore_idle_status)
            else:
                self._restore_idle_status()
            return
        item = self._point_target
        if item is None or not background_win.windows_same(item.window, info):
            self._set_status("请点在要记位置的那一扇窗口里面。按 Esc 取消。", "#1a5276")
            self._arm_pick_listener()
            return
        try:
            sender = background_win.BackgroundSender()
            point = sender.point_from_screen(item.window, x, y)
        except background_win.BackgroundError as exc:
            self._pick_mode = None
            self._point_target = None
            self._sync_controls()
            self._alert(exc.user_message)
            return
        if point is None:
            self._set_status("请点在窗口里面，不要点到边框外面。按 Esc 取消。", "#1a5276")
            self._arm_pick_listener()
            return
        item.point = point
        self._pick_mode = None
        self._point_target = None
        self._clear_error()
        self._sync_controls()
        self._set_status("已记下位置。", "#1f8a3b")
        self.root.after(900, self._restore_idle_status)

    def _open_window_list(self):
        if self.running or not background_win.SUPPORTED:
            return
        try:
            windows = background_win.list_windows(self._our_hwnd())
        except background_win.BackgroundError as exc:
            self._alert(exc.user_message)
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("选择窗口")
        dialog.transient(self.root)
        dialog.configure(bg="#f4f6f8")
        dialog.geometry("420x360")
        tk.Label(
            dialog,
            text="可以多选。按住 Ctrl 再点，就能一次添加好几扇窗口。",
            bg="#f4f6f8",
            fg="#1c2830",
            font=(self.font, 11),
            wraplength=380,
            justify="left",
        ).pack(anchor="w", padx=12, pady=(12, 6))
        frame = tk.Frame(dialog, bg="#f4f6f8")
        frame.pack(fill="both", expand=True, padx=12)
        scroll = tk.Scrollbar(frame)
        scroll.pack(side="right", fill="y")
        box = tk.Listbox(
            frame,
            font=(self.font, 11),
            activestyle="dotbox",
            yscrollcommand=scroll.set,
            exportselection=False,
            selectmode="extended",
        )
        box.pack(side="left", fill="both", expand=True)
        scroll.configure(command=box.yview)
        if not windows:
            box.insert("end", "没有找到别的窗口。请先打开游戏。")
        for item in windows:
            box.insert("end", _short_text(item.title, 40))

        def choose():
            if not windows:
                return
            selected = box.curselection()
            if not selected:
                messagebox.showerror("请看一下", "请先点列表里的一行。", parent=dialog)
                return
            added = 0
            skipped = []
            for index in selected:
                info = windows[index]
                if self._same_as_listed(info) is not None:
                    skipped.append(info.title)
                    continue
                self.targets.append(ClickTarget(info))
                added += 1
            self._refresh_window_rows()
            self._sync_controls()
            dialog.destroy()
            if added == 0:
                self._alert("选中的窗口都已经在列表里了。")
            elif skipped:
                self._show_error_line("有 %d 个窗口已经在列表里，跳过了。" % len(skipped))

        box.bind("<Double-Button-1>", lambda _event: choose())
        buttons = tk.Frame(dialog, bg="#f4f6f8")
        buttons.pack(fill="x", padx=12, pady=12)
        tk.Button(
            buttons,
            text="添加选中的",
            command=choose,
            bg="#1f8a3b",
            fg="white",
            relief="flat",
            padx=12,
            pady=4,
            font=(self.font, 11),
        ).pack(side="right")
        tk.Button(
            buttons,
            text="取消",
            command=dialog.destroy,
            bg="#e8eef4",
            fg="#173f5f",
            relief="flat",
            padx=12,
            pady=4,
            font=(self.font, 11),
        ).pack(side="right", padx=(0, 8))
        dialog.grab_set()

    def _read_settings(self):
        pair, err = validate_intervals(self.min_var.get(), self.max_var.get())
        if err:
            return None, err
        mode = self.mode.get()
        if mode == "keyboard":
            if self.target_key is None:
                return None, "你选了键盘，但还没指定按哪个键。请先点「选一个键」。"
            if keys_match(self.target_key, self.hotkey_key):
                return None, (
                    "快捷键不能和要连按的键是同一个，不然一按下去就会马上停。"
                    "请把快捷键改成别的，比如 F8。"
                )
        elif mode != "mouse":
            return None, "请选择鼠标按键或键盘按键。"
        if self.mouse_button.get() not in MOUSE_BUTTONS and mode == "mouse":
            return None, "请选择左键、右键或中键。"
        delivery = self.delivery.get()
        style = "click"
        targets = []
        if delivery == "background":
            if not background_win.SUPPORTED:
                return None, "后台指定窗口只能在 Windows 上使用。请改回「当前最前面的窗口」。"
            if not self.targets:
                return None, "请先添加至少一个窗口。可以在窗口上点一下，或从列表里添加。"
            if mode == "mouse" and self.repeat_style.get() == "hold":
                style = "hold"
            elif self.repeat_style.get() == "hold":
                return None, "按住不放只用于鼠标。键盘请改回「一下一下地点」。"
            for item in self.targets:
                item.alive = True
                item.status = ""
            targets = list(self.targets)
        elif delivery != "front":
            return None, "请选择发给最前面的窗口，或指定窗口。"
        return {
            "mode": mode,
            "button": self.mouse_button.get(),
            "key": self.target_key,
            "min_s": pair[0],
            "max_s": pair[1],
            "delivery": delivery,
            "style": style,
            "targets": targets,
        }, None

    def start_from_button(self):
        # 最前面的窗口：先倒计时，避免第一下点在「开始」自己身上。
        # 指定窗口：消息直接送进去，不用抢焦点，所以马上开始。
        self._start(immediate=self.delivery.get() == "background")

    def toggle(self):
        """全局快捷键：正在跑就停，没在跑就开始（马上开始，不倒计时）。"""
        if self._awaiting_key:
            return
        if self.running:
            self.stop()
        else:
            self._start(immediate=True)

    def _start(self, immediate):
        if self.running:
            return
        if self._awaiting_key:
            self._awaiting_key = None
            self._awaiting_seen = False
        if self._pick_mode:
            self._cancel_pick()
        settings, err = self._read_settings()
        if err:
            self._sync_controls()
            self._alert(err)
            return
        try:
            action = self._make_action(settings)
        except Exception as exc:
            traceback.print_exc()
            self._alert(self._error_text(exc))
            return

        # 换一个新的停止信号。旧线程拿着的是旧信号，已经被设上，会自己退出。
        self._stop_event.set()
        self._stop_event = threading.Event()
        stop_event = self._stop_event
        self._run_token += 1
        token = self._run_token
        self.click_count = 0
        self.count_var.set("已连点：0 次")
        self.running = True
        self._holding = settings["style"] == "hold"
        self._hold_started = time.monotonic() if self._holding else None
        self._clear_error()
        self._mark_running_buttons()
        self._sync_controls()

        if immediate:
            self._show_running_status()
            self._launch(stop_event, token, settings, action)
        else:
            self._set_status("%d 秒后开始，请点一下目标窗口" % COUNTDOWN_SECONDS, "#b26a00")
            self.root.title("连点器 — %d 秒后开始" % COUNTDOWN_SECONDS)
            self._countdown(COUNTDOWN_SECONDS, stop_event, token, settings, action)

    def _mark_running_buttons(self):
        self.start_btn.configure(state="disabled", bg="#9db8a6")
        self.stop_btn.configure(state="normal", bg="#c0392b")

    def _mark_idle_buttons(self):
        self.start_btn.configure(state="normal", bg="#1f8a3b")
        self.stop_btn.configure(state="disabled", bg="#e0c4c1")

    def _countdown(self, left, stop_event, token, settings, action):
        if token != self._run_token or not self.running:
            return
        if left <= 0:
            self._show_running_status()
            self._launch(stop_event, token, settings, action)
            return
        self._set_status("%d 秒后开始，请点一下目标窗口" % left, "#b26a00")
        self.root.title("连点器 — %d 秒后开始" % left)
        self.root.after(
            1000,
            lambda: self._countdown(left - 1, stop_event, token, settings, action),
        )

    def _live_targets(self):
        return [item for item in self.targets if item.alive]

    def _show_running_status(self):
        if self.delivery.get() == "background":
            count = len(self._live_targets())
            if self._holding:
                text = "正在按住 · %d 个窗口" % count
                title = "连点器 — 正在按住 %d 个窗口" % count
            else:
                text = "正在连点 · %d 个窗口" % count
                title = "连点器 — 正在连点 %d 个窗口" % count
            self._set_status(text, "#1f8a3b")
            self.root.title(title)
            return
        if self._holding:
            self._set_status("正在按住", "#1f8a3b")
            self.root.title("连点器 — 正在按住")
        else:
            self._set_status("正在连点", "#1f8a3b")
            self.root.title("连点器 — 正在连点")

    def _watch_held(self, sender, settings):
        """按住期间不重复发按下，只看窗口还在不在。坏掉的那一扇松开，其余继续。"""
        dropped = []
        for item in settings["targets"]:
            if not item.alive:
                continue
            try:
                sender.center_point(item.window)
            except background_win.BackgroundError as exc:
                item.alive = False
                item.status = exc.user_message
                try:
                    sender.release_hwnd(item.window.hwnd)
                except Exception:
                    pass
                dropped.append(item)
        if dropped:
            self.root.after(0, lambda found=tuple(dropped): self._note_dropped(found))
        if not any(item.alive for item in settings["targets"]):
            raise background_win.BackgroundError("没有还能点的窗口了，连点已全部停止。")

    def _note_dropped(self, items):
        if not self.root.winfo_exists():
            return
        text = " ".join(item.status for item in items if item.status)
        if any(one.alive for one in self.targets):
            text = (text + " 其他窗口还在继续。").strip()
            self._show_error_line(text)
            if self.running:
                self._show_running_status()
        self._refresh_window_rows()

    def _act_on_targets(self, sender, settings, hold):
        """同一轮里给每扇还活着的窗口发一次。关掉或最小化的只停那一扇。"""
        dropped = []
        for item in settings["targets"]:
            if not item.alive:
                continue
            try:
                point = item.point
                if point is None:
                    point = sender.center_point(item.window)
                if hold:
                    sender.hold_down(item.window, settings["button"], point)
                elif settings["mode"] == "mouse":
                    sender.click(item.window, settings["button"], point)
                else:
                    sender.tap_key(item.window, settings["key"])
            except background_win.BackgroundError as exc:
                item.alive = False
                item.status = exc.user_message
                if hold:
                    try:
                        sender.release_hwnd(item.window.hwnd)
                    except Exception:
                        pass
                dropped.append(item)
        if dropped:
            self.root.after(0, lambda found=tuple(dropped): self._note_dropped(found))
        if not any(item.alive for item in settings["targets"]):
            raise background_win.BackgroundError("没有还能点的窗口了，连点已全部停止。")

    def _make_action(self, settings):
        if settings["delivery"] != "background":
            self._sender = None
            return build_action(settings["mode"], settings["button"], settings["key"])
        sender = background_win.BackgroundSender()
        self._sender = sender
        if settings["style"] == "hold":
            return ("hold", sender, settings)
        if settings["mode"] == "mouse":

            def action():
                self._act_on_targets(sender, settings, hold=False)

            return action

        def action():
            self._act_on_targets(sender, settings, hold=False)

        return action

    def _error_text(self, exc):
        if isinstance(exc, background_win.BackgroundError):
            return exc.user_message
        return explain_runtime_error(exc)

    def _launch(self, stop_event, token, settings, action):
        def on_click():
            if token != self._run_token:
                stop_event.set()
                return
            self.click_count += 1

        def run():
            try:
                if isinstance(action, tuple) and action and action[0] == "hold":
                    _kind, sender, hold_settings = action

                    def press():
                        self._act_on_targets(sender, hold_settings, hold=True)

                    hold_loop(
                        stop_event,
                        press,
                        sender.release,
                        lambda: self._watch_held(sender, hold_settings),
                    )
                else:
                    click_loop(
                        stop_event,
                        settings["min_s"],
                        settings["max_s"],
                        action,
                        on_click,
                    )
            except Exception as exc:
                traceback.print_exc()
                self.root.after(0, lambda e=exc: self._on_action_error(e, token))

        self._worker = threading.Thread(target=run, name="autoclick", daemon=True)
        self._worker.start()

    def _on_action_error(self, exc, token):
        if token != self._run_token:
            return
        self.stop(clear_error=False)
        try:
            if self.root.winfo_exists():
                self._alert(self._error_text(exc))
        except tk.TclError:
            pass

    def stop(self, clear_error=True):
        """立刻停止。后台如果正在等待下一次点击，会马上被叫醒。"""
        self._run_token += 1
        was_running = self.running
        self.running = False
        self._holding = False
        self._hold_started = None
        self._stop_event.set()
        self._awaiting_key = None
        self._awaiting_seen = False
        if self._sender is not None:
            try:
                self._sender.release()
            except Exception:
                traceback.print_exc()
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        self._mark_idle_buttons()
        self._sync_controls()
        if was_running or self.status_var.get() != "已停止":
            self._restore_idle_status()
        if clear_error:
            self._clear_error()

    def _pump_count(self):
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        background = getattr(self, "delivery", None) is not None and self.delivery.get() == "background"
        live = len(self._live_targets()) if background else 0
        if self._holding and self._hold_started is not None:
            seconds = int(time.monotonic() - self._hold_started)
            if background:
                self.count_var.set("已按住：%d 秒 · %d 个窗口" % (seconds, live))
            else:
                self.count_var.set("已按住：%d 秒" % seconds)
        elif background and self.running:
            self.count_var.set("已连点：%d 次 · %d 个窗口各一次" % (self.click_count, live))
        else:
            self.count_var.set("已连点：%d 次" % self.click_count)
        self.root.after(100, self._pump_count)

    def _on_close(self):
        self.running = False
        self._holding = False
        self._run_token += 1
        self._stop_event.set()
        self._stop_pick_listener()
        if self._sender is not None:
            try:
                self._sender.release()
            except Exception:
                pass
        if self.listener is not None:
            try:
                self.listener.stop()
            except Exception:
                pass
        self.root.destroy()


def main():
    # 要在创建窗口之前设置，Windows 上字才不会发糊。
    if sys.platform == "win32":
        try:
            from ctypes import windll

            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                from ctypes import windll

                windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    root = tk.Tk()
    AutoClickerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
