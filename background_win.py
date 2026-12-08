# -*- coding: utf-8 -*-
"""把点击和按键直接送给一个指定的 Windows 窗口。

这里用的是 PostMessage，不是 SetForegroundWindow，也不是模拟真实鼠标。
所以目标窗口可以留在后面，当前正在用的窗口不会被抢走。

只有 Windows 能这么做。macOS 和 Linux 上 SUPPORTED 是 False。
"""

import sys
import ctypes
from ctypes import wintypes

SUPPORTED = sys.platform == "win32"

# 鼠标消息。坐标必须是窗口客户区里的坐标，不是屏幕坐标。
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010

GA_ROOT = 2
GW_OWNER = 4

# 这些键的扫描码要带「扩展键」标记，后台游戏才认。
_EXTENDED_NAMES = {
    "up",
    "down",
    "left",
    "right",
    "insert",
    "delete",
    "home",
    "end",
    "page_up",
    "page_down",
    "ctrl_r",
    "alt_r",
}

_BUTTON_MESSAGES = {
    "left": (WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON),
    "right": (WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON),
    "middle": (WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON),
}


class BackgroundError(Exception):
    """给用户看的中文错误。程序会停下来，不会闪退。"""

    def __init__(self, message):
        super(BackgroundError, self).__init__(message)
        self.user_message = message


class TargetWindow(object):
    """hwnd 是真正收消息的窗口，root 是最外层那个，用来显示标题、判断还在不在。"""

    def __init__(self, hwnd, root, title):
        self.hwnd = int(hwnd)
        self.root = int(root)
        self.title = title or "（没有标题）"

    def __repr__(self):
        return "TargetWindow(%s, %r)" % (self.hwnd, self.title)


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def make_mouse_lparam(x, y):
    """把客户区里的 x、y 收成 Windows 要求的一个整数。"""
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def make_key_lparam(scan, is_up, extended):
    """键盘消息的 lParam。

    很多游戏（包括我的世界 Java 版）不只看虚拟键码，还要看扫描码。
    只发一个键码、不带扫描码时，后台按键经常没反应。
    """
    value = 1 | ((int(scan) & 0xFF) << 16)
    if extended:
        value |= 1 << 24
    if is_up:
        value |= (1 << 30) | (1 << 31)
    return value


def mouse_messages(button, x, y, down=True, up=True):
    """一组要发给窗口的鼠标消息。先移动，再按下，再松开。"""
    try:
        down_msg, up_msg, marker = _BUTTON_MESSAGES[button]
    except KeyError:
        raise BackgroundError("后台连点只支持左键、右键和中键。")
    point = make_mouse_lparam(x, y)
    messages = [(WM_MOUSEMOVE, 0, point)]
    if down:
        messages.append((down_msg, marker, point))
    if up:
        messages.append((up_msg, 0, point))
    return messages


def key_messages(vk, scan, extended):
    """按下再松开。不另外发字符消息，避免有的程序打出两个字。"""
    if not vk:
        raise BackgroundError("这个键没法发给后台窗口。请换一个，比如空格或字母。")
    return [
        (WM_KEYDOWN, int(vk), make_key_lparam(scan, False, extended)),
        (WM_KEYUP, int(vk), make_key_lparam(scan, True, extended)),
    ]


def window_name(target):
    """给提示用的短标题。"""
    title = (getattr(target, "title", "") or "这个窗口").strip() or "这个窗口"
    if len(title) > 24:
        title = title[:24] + "…"
    return "「%s」" % title


def windows_same(a, b):
    """是不是同一扇窗口。外层窗口相同，或接收点击的窗口相同，都算同一个。"""
    if a is None or b is None:
        return False
    return int(a.root) == int(b.root) or int(a.hwnd) == int(b.hwnd)


def clamp_client_point(width, height, x, y):
    if width <= 0 or height <= 0:
        raise BackgroundError("这个窗口缩得太小，或者被最小化了，点不到。请先把它还原，不用放到最前面。")
    return max(0, min(int(x), width - 1)), max(0, min(int(y), height - 1))


def should_list_window(title, hwnd, exclude_hwnds, visible, area):
    """列表里要不要出现这个窗口。没有标题的、看不见的、连点器自己，都不要。"""
    if not visible or area <= 0:
        return False
    if hwnd in exclude_hwnds:
        return False
    cleaned = " ".join((title or "").split())
    if not cleaned:
        return False
    if cleaned == "Program Manager" or cleaned.startswith("连点器"):
        return False
    return True


def pick_child_hwnd(root_area, children):
    """有的程序（比如部分基岩版）真正收点击的是里面的子窗口。

    children 是 (hwnd, 面积) 的列表。子窗口够大时就用它，否则用外层窗口。
    返回 None 表示用外层窗口。
    """
    best_hwnd = None
    best_area = 0
    for hwnd, area in children:
        if area > best_area:
            best_hwnd = hwnd
            best_area = area
    if best_hwnd is not None and root_area > 0 and best_area >= root_area * 0.4:
        return best_hwnd
    return None


def virtual_key_of(key):
    """从 pynput 的按键里取出虚拟键码，以及它是不是扩展键。

    还没换成 Windows 键码的字符键，返回 ('char', 字符)。
    """
    name = getattr(key, "name", "") or ""
    extended = name in _EXTENDED_NAMES
    vk = getattr(key, "vk", None)
    if not vk:
        value = getattr(key, "value", None)
        vk = getattr(value, "vk", None)
    if vk:
        return int(vk), extended
    char = getattr(key, "char", None)
    if char and len(char) == 1:
        return ("char", char), extended
    return None, extended


def _load_user32():
    if not SUPPORTED:
        raise BackgroundError("后台指定窗口只能在 Windows 上使用。")
    user32 = ctypes.windll.user32
    user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = [POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
    user32.ScreenToClient.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
    user32.VkKeyScanW.restype = ctypes.c_short
    user32.EnumWindows.argtypes = [_enum_type(), wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumChildWindows.argtypes = [wintypes.HWND, _enum_type(), wintypes.LPARAM]
    user32.EnumChildWindows.restype = wintypes.BOOL
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    return user32


class BackgroundSender(object):
    """真正去发消息的对象。一次连点共用一个，停止时负责松开按住的键。"""

    def __init__(self, user32=None):
        self.user32 = user32 if user32 is not None else _load_user32()
        # 可以同时按住好几扇窗口。停止时逐个松开。
        self._held = []

    def release(self):
        """松开所有按住的鼠标键。可以安全地调用很多次。"""
        held = self._held
        self._held = []
        for item in held:
            self._release_item(item)

    def release_hwnd(self, hwnd):
        """只松开某一扇窗口，其他窗口继续按住。"""
        hwnd = int(hwnd)
        kept = []
        for item in self._held:
            if item[0] == hwnd:
                self._release_item(item)
            else:
                kept.append(item)
        self._held = kept

    def _release_item(self, item):
        hwnd, button, x, y = item
        if not self._is_window(hwnd):
            return
        try:
            for msg, wparam, lparam in mouse_messages(button, x, y, down=False, up=True):
                self._post(hwnd, msg, wparam, lparam)
        except BackgroundError:
            return

    def ensure_open(self, target):
        if target is None or not self._is_window(target.hwnd) or not self._is_window(target.root):
            raise BackgroundError("%s已经关掉了，这一扇已停止。" % window_name(target))

    def click(self, target, button, point):
        self.ensure_open(target)
        x, y = self._ready_point(target, point)
        for msg, wparam, lparam in mouse_messages(button, x, y, down=True, up=True):
            self._post(target.hwnd, msg, wparam, lparam)

    def hold_down(self, target, button, point):
        self.ensure_open(target)
        x, y = self._ready_point(target, point)
        for msg, wparam, lparam in mouse_messages(button, x, y, down=True, up=False):
            self._post(target.hwnd, msg, wparam, lparam)
        self._held.append((int(target.hwnd), button, x, y))

    def tap_key(self, target, key):
        self.ensure_open(target)
        if self._is_iconic(target.root):
            raise BackgroundError(
                "%s最小化了，这一扇已停止。请先还原它，不用放到最前面。" % window_name(target)
            )
        vk, extended = self._resolve_vk(key)
        scan = int(self.user32.MapVirtualKeyW(vk, 0) or 0)
        for msg, wparam, lparam in key_messages(vk, scan, extended):
            self._post(target.hwnd, msg, wparam, lparam)

    def center_point(self, target):
        self.ensure_open(target)
        width, height = self._client_size(target.hwnd)
        if self._is_iconic(target.root):
            raise BackgroundError(
                "%s最小化了，这一扇已停止。请先还原它，不用放到最前面。" % window_name(target)
            )
        return clamp_client_point(width, height, width // 2, height // 2)

    def point_from_screen(self, target, screen_x, screen_y):
        """屏幕上的一个点，如果落在这个窗口里面，就换成客户区坐标。"""
        self.ensure_open(target)
        point = POINT(int(screen_x), int(screen_y))
        if not self.user32.ScreenToClient(target.hwnd, ctypes.byref(point)):
            return None
        width, height = self._client_size(target.hwnd)
        if point.x < 0 or point.y < 0 or point.x >= width or point.y >= height:
            return None
        return int(point.x), int(point.y)

    def _ready_point(self, target, point):
        width, height = self._client_size(target.hwnd)
        if self._is_iconic(target.root):
            raise BackgroundError(
                "%s最小化了，这一扇已停止。请先还原它，不用放到最前面。" % window_name(target)
            )
        if point is None:
            point = (width // 2, height // 2)
        return clamp_client_point(width, height, point[0], point[1])

    def _resolve_vk(self, key):
        vk, extended = virtual_key_of(key)
        if isinstance(vk, tuple) and vk and vk[0] == "char":
            scanned = self.user32.VkKeyScanW(vk[1])
            if scanned == -1:
                raise BackgroundError("这个键没法发给后台窗口。请换一个，比如空格或字母。")
            # 低字节是键码。需要 Shift 才能打出的符号，后台可能不对，界面上会说明。
            return int(scanned) & 0xFF, extended
        if not vk:
            raise BackgroundError("这个键没法发给后台窗口。请换一个，比如空格或字母。")
        return int(vk), extended

    def _client_size(self, hwnd):
        rect = RECT()
        if not self.user32.GetClientRect(hwnd, ctypes.byref(rect)):
            raise BackgroundError("读不到这个窗口的大小。请重新选择窗口。")
        return int(rect.right - rect.left), int(rect.bottom - rect.top)

    def _is_window(self, hwnd):
        try:
            return bool(self.user32.IsWindow(hwnd))
        except Exception:
            return False

    def _is_iconic(self, hwnd):
        try:
            return bool(self.user32.IsIconic(hwnd))
        except Exception:
            return False

    def _post(self, hwnd, msg, wparam, lparam):
        # 故意用 PostMessage，不用 SendMessage。
        # SendMessage 会干等对方处理完，对方卡住时连点器也会卡住。
        # 这里也不调用 SetForegroundWindow，避免把游戏抢到最前面。
        ok = self.user32.PostMessageW(hwnd, int(msg), int(wparam), int(lparam))
        if not ok:
            raise BackgroundError("没能把操作送进那个窗口。请确认它还开着，并且没有最小化。")


_user32_cached = None
_ENUM_PROC = None


def _enum_type():
    """Windows 回调类型。Linux 上没有 WINFUNCTYPE，所以等到真的要用时再创建。"""
    global _ENUM_PROC
    if _ENUM_PROC is None:
        _ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    return _ENUM_PROC


def _prepare_user32():
    global _user32_cached
    if _user32_cached is None:
        _user32_cached = _load_user32()
    return _user32_cached


def cursor_pos(user32=None):
    user32 = user32 or _prepare_user32()
    point = POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        return None
    return int(point.x), int(point.y)


def _title_of(user32, hwnd):
    buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buffer, 512)
    return buffer.value


def _root_of(user32, hwnd):
    root = user32.GetAncestor(hwnd, GA_ROOT)
    return int(root or hwnd)


def _area_of(user32, hwnd):
    rect = RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return 0
    return max(0, int(rect.right - rect.left)) * max(0, int(rect.bottom - rect.top))


def _child_areas(user32, root):
    found = []

    def callback(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            found.append((int(hwnd), _area_of(user32, hwnd)))
        return True

    callback = _enum_type()(callback)

    user32.EnumChildWindows(root, callback, 0)
    return found


def describe_hwnd(user32, hwnd, prefer_clicked=True):
    root = _root_of(user32, hwnd)
    title = _title_of(user32, root) or _title_of(user32, hwnd)
    children = _child_areas(user32, root)
    chosen = pick_child_hwnd(_area_of(user32, root), children)
    message_hwnd = root if chosen is None else chosen
    # 用户亲手点中的那个子窗口如果有面积，就认它，比猜一个子窗口更准。
    if prefer_clicked and int(hwnd) != root and _area_of(user32, hwnd) > 100:
        message_hwnd = int(hwnd)
    return TargetWindow(message_hwnd, root, title)


def window_at_screen_point(x, y, our_hwnd):
    """看屏幕上这个点下面是哪个窗口。点在连点器自己身上时返回 ('self', None)。"""
    user32 = _prepare_user32()
    hwnd = user32.WindowFromPoint(POINT(int(x), int(y)))
    if not hwnd:
        return "empty", None
    hwnd = int(hwnd)
    root = _root_of(user32, hwnd)
    our = int(our_hwnd or 0)
    our_root = _root_of(user32, our) if our else 0
    title = _title_of(user32, root)
    if hwnd == our or root == our_root or (title or "").startswith("连点器"):
        return "self", None
    return "ok", describe_hwnd(user32, hwnd, prefer_clicked=True)


def list_windows(our_hwnd):
    """当前看得见、并且有标题的顶层窗口。"""
    user32 = _prepare_user32()
    our = int(our_hwnd or 0)
    our_root = _root_of(user32, our) if our else 0
    exclude = {hwnd for hwnd in (our, our_root) if hwnd}
    found = []

    def callback(hwnd, _lparam):
        hwnd = int(hwnd)
        visible = bool(user32.IsWindowVisible(hwnd))
        title = _title_of(user32, hwnd)
        area = _area_of(user32, hwnd)
        if should_list_window(title, hwnd, exclude, visible, area):
            found.append(describe_hwnd(user32, hwnd, prefer_clicked=False))
        return True

    callback = _enum_type()(callback)
    user32.EnumWindows(callback, 0)
    found.sort(key=lambda item: item.title.lower())
    return found
