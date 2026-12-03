import contextlib
import ctypes as C
import ctypes.util
import os
import shutil
import subprocess
import sys


@contextlib.contextmanager
def windows_controls():
    from ctypes import wintypes
    from .layout import DisplayError
    api = C.WinDLL("user32", use_last_error=True)
    kernel = C.WinDLL("kernel32", use_last_error=True)
    hotkey = 0x444f
    if not api.RegisterHotKey(None, hotkey, 0x4003, 0x7a):  # MOD_NOREPEAT | Ctrl | Alt, F11
        raise DisplayError("Ctrl+Alt+F11 已被占用，无法注册恢复键。")
    launcher = None
    try:
        parent = os.environ.get("DESKOFF_LAUNCHER_PID")
        if parent:
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            launcher = kernel.OpenProcess(0x00100000, False, int(parent))  # SYNCHRONIZE
            if not launcher:
                raise DisplayError("DeskOff 启动窗口已关闭。")
        if not kernel.SetThreadExecutionState(0x80000003):
            raise DisplayError("Windows 无法为远程桌面保持唤醒。")
        msg = wintypes.MSG()

        def pressed():
            if launcher and kernel.WaitForSingleObject(launcher, 0) == 0:
                return True
            return bool(api.PeekMessageW(C.byref(msg), None, 0x0312, 0x0312, 1)
                        and msg.wParam == hotkey)
        yield pressed
    finally:
        if launcher:
            kernel.CloseHandle(launcher)
        kernel.SetThreadExecutionState(0x80000000)
        api.UnregisterHotKey(None, hotkey)


@contextlib.contextmanager
def x11_hotkey():
    # A passive F12 grab only. The X connection is dedicated to this shortcut.
    name = ctypes.util.find_library("X11")
    if not name:
        yield lambda: False
        return
    x = C.CDLL(name)
    ptr = C.c_void_p
    x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [C.c_char_p], ptr
    x.XDefaultRootWindow.argtypes, x.XDefaultRootWindow.restype = [ptr], C.c_ulong
    x.XKeysymToKeycode.argtypes, x.XKeysymToKeycode.restype = [ptr, C.c_ulong], C.c_ubyte
    x.XGrabKey.argtypes = [ptr, C.c_int, C.c_uint, C.c_ulong, C.c_int, C.c_int, C.c_int]
    x.XSync.argtypes = [ptr, C.c_int]
    x.XPending.argtypes = [ptr]
    x.XNextEvent.argtypes = [ptr, ptr]
    x.XCloseDisplay.argtypes = [ptr]
    x.XSetErrorHandler.argtypes, x.XSetErrorHandler.restype = [ptr], ptr
    display = x.XOpenDisplay(None)
    if not display:
        yield lambda: False
        return
    failed = []

    @C.CFUNCTYPE(C.c_int, ptr, ptr)
    def grab_error(_display, _event):
        failed.append(True)
        return 0

    try:
        root = x.XDefaultRootWindow(display)
        code = x.XKeysymToKeycode(display, 0xffc9)  # XK_F12
        previous = x.XSetErrorHandler(grab_error)
        try:
            if code:
                for mask in (0, 2, 16, 18):  # Caps Lock / usual Num Lock modifier
                    x.XGrabKey(display, code, mask, root, 0, 1, 1)
                x.XSync(display, 0)
        finally:
            x.XSetErrorHandler(previous)
        if failed or not code:
            print("部分 F12 按键组合不可用，仍可再次启动 DeskOff 或执行 restore。", file=sys.stderr)

        def pressed():
            event = (C.c_long * 24)()
            while x.XPending(display):
                x.XNextEvent(display, C.byref(event))
                if C.cast(event, C.POINTER(C.c_int))[0] == 2:  # KeyPress
                    return True
            return False
        yield pressed
    finally:
        x.XCloseDisplay(display)


@contextlib.contextmanager
def linux_awake(backend):
    commands = []
    if backend == "gnome" and shutil.which("gnome-session-inhibit"):
        commands.append(["gnome-session-inhibit", "--inhibit", "idle:suspend", "--reason", "DeskOff", "cat"])
    if shutil.which("systemd-inhibit"):
        commands.append(["systemd-inhibit", "--what=idle:sleep", "--mode=block",
                         "--who=DeskOff", "--why=Remote display session", "cat"])
    process = None
    for command in commands:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        try:
            process.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            break
        process.stdin.close()
        process = None
    if process is None:
        print("桌面未提供可用的休眠抑制器，远程使用时将遵循系统休眠设置。", file=sys.stderr)
    try:
        yield
    finally:
        if process:
            process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()


@contextlib.contextmanager
def controls(backend):
    if os.name == "nt":
        with windows_controls() as pressed:
            yield pressed
    else:
        shortcut = x11_hotkey() if backend == "x11" else contextlib.nullcontext(lambda: False)
        with linux_awake(backend), shortcut as pressed:
            yield pressed
