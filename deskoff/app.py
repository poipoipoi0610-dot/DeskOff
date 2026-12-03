import argparse
import contextlib
import ctypes
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from .controls import controls
from .layout import DisplayError, remote_views
from .session import enter_locked, restore_locked
from .store import Store, user_directory

TRIAL_SECONDS = 20


def desktop():
    if sys.platform == "win32":
        from .windows import Windows
        session = ctypes.c_uint32()
        if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
            raise DisplayError("无法确定 Windows 控制台会话。")
        return Windows(), f"windows/{session.value}"
    if sys.platform != "linux":
        raise DisplayError("macOS 请使用仓库 macos 目录里的原生应用。")
    kind = os.getenv("XDG_SESSION_TYPE", "")
    if kind == "wayland" or (kind != "x11" and os.environ.get("WAYLAND_DISPLAY")):
        from .gnome import Gnome
        environment = os.getenv("XDG_CURRENT_DESKTOP", "").upper()
        if environment and "GNOME" not in environment and "UNITY" not in environment:
            raise DisplayError("此 Wayland 桌面未提供受支持的显示后端。请选择 GNOME Wayland 或 X11。")
        return Gnome(), "gnome/" + os.getenv("WAYLAND_DISPLAY", "wayland-0")
    if os.environ.get("DISPLAY"):
        from .x11 import X11
        return X11(), "x11/" + os.environ["DISPLAY"]
    raise DisplayError("未找到图形会话。请从需要关屏的本机桌面运行 DeskOff。")


def show(layout):
    outputs = sorted(layout.outputs, key=lambda o: (o.name.casefold(), o.id))
    for index, output in enumerate(outputs, 1):
        v = output.view
        status = f"{v.width}×{v.height}  ({v.x}, {v.y})" if v else "已连接，未启用"
        if v and v.primary:
            status += "  主屏"
        print(f"  {index:2}   {output.name}   {status}")
    return outputs


def configure(store, driver, args):
    layout = driver.read()
    outputs = show(layout)
    if len(outputs) < 2:
        raise DisplayError("当前只识别到一个输出。请先连接 HDMI 显示模拟器或启用虚拟显示驱动，再运行 setup。")
    if not args:
        print("输入 实体屏编号=远程输出编号。双屏示例为 1=3 2=4。")
        args = input("配对 > ").split()
    try:
        pairs = []
        for arg in args:
            left, right = arg.split("=")
            a, b = int(left), int(right)
            if min(a, b) < 1 or max(a, b) > len(outputs):
                raise ValueError()
            pairs.append([outputs[a-1].id, outputs[b-1].id])
    except ValueError as err:
        raise DisplayError("配对格式应为列表中的两个编号，例如 1=2。") from err
    wanted = remote_views(layout, pairs)
    driver.apply(layout, wanted, check=True, restore=False)
    store.write(store.config, {"backend": driver.name, "pairs": pairs})
    print("配对已保存。运行 trial 可试关 20 秒。")


def launch_guard(token):
    # Both the source checkout and the distributable zipapp re-enter through
    # their real entry point. The guard has its own console lifetime.
    entry = sys.argv[0]
    args = ([sys.executable, "-m", "deskoff"] if Path(entry).name == "__main__.py"
            else [sys.executable, str(Path(entry).resolve())])
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    guard = subprocess.Popen([*args, "_watch", token], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, **options)
    ready = guard.stdout.read(1)
    guard.stdout.close()
    if ready != b"1":
        guard.stdin.close()
        raise DisplayError("无法启动独立恢复进程。")
    return guard


def watchdog(store, token):
    driver, scope = desktop()
    sys.stdout.buffer.write(b"1")
    sys.stdout.buffer.flush()
    sys.stdin.buffer.read()
    for delay in (0, 1, 3):
        time.sleep(delay)
        try:
            with store.locked():
                restore_locked(store, driver, scope, token)
            return 0
        except Exception as err:
            last_error = str(err)
    (store.root / "recovery.log").write_text(last_error + "\n", encoding="utf-8")
    return 1


def command(args):
    parser = argparse.ArgumentParser(prog="deskoff", description="DeskOff 下班关屏 · 让实体屏休息，继续使用远程桌面")
    parser.add_argument("action", nargs="?", default="toggle", choices=["list", "setup", "trial", "off", "restore", "toggle", "_watch"],
                        metavar="{list,setup,trial,off,restore,toggle}")
    parser.add_argument("pairs", nargs="*", metavar="N=M")
    parser.add_argument("--version", action="version", version="DeskOff 1.0.0")
    opts = parser.parse_args(args)
    store = Store(user_directory())
    if opts.action == "_watch" and len(opts.pairs) == 1:
        return watchdog(store, opts.pairs[0])
    if opts.action != "setup" and opts.pairs:
        parser.error("只有 setup 接受配对编号")
    driver, scope = desktop()
    if opts.action == "list":
        show(driver.read())
        return 0
    with contextlib.ExitStack() as resources:
        with store.locked():
            record = store.read(store.journal)
            if opts.action == "restore" or (record and opts.action == "toggle"):
                changed = restore_locked(store, driver, scope)
                print("已恢复原显示布局。" if changed else "当前没有待恢复的会话。")
                return 0
            if record:
                if opts.action == "off" and record["scope"] == scope:
                    print("已有会话或恢复快照，再次打开 DeskOff 即可恢复。")
                    return 0
                raise DisplayError("请先运行 restore 恢复原布局。")
            if opts.action == "setup":
                configure(store, driver, opts.pairs)
                return 0
            config = store.read(store.config)
            first = config is None and opts.action == "toggle"
            if first:
                print("首次启动，请为每块实体屏选择一个虚拟显示器或 HDMI 模拟器。")
                configure(store, driver, [])
                config = store.read(store.config)
            if not config or config.get("backend") != driver.name:
                raise DisplayError("请先在当前桌面运行 setup 完成配对。")
            trial = first or opts.action == "trial"
            pressed = resources.enter_context(controls(driver.name))
            token, guard = enter_locked(store, driver, scope, config["pairs"], launch_guard)
            resources.callback(guard.stdin.close)
        if trial:
            print(f"已切换到远程输出，{TRIAL_SECONDS} 秒后自动恢复。", flush=True)
        else:
            print("远程显示已启用。再次打开 DeskOff 或执行 restore 可恢复。", flush=True)
        shortcut = {"windows": "Ctrl+Alt+F11", "x11": "F12"}.get(driver.name)
        if shortcut:
            print("恢复快捷键为 " + shortcut, flush=True)
        deadline = time.monotonic() + TRIAL_SECONDS if trial else None
        while True:
            try:
                time.sleep(0.25)
                current = store.read(store.journal)
                if not current or current["token"] != token:
                    return 0
                if not pressed() and (deadline is None or time.monotonic() < deadline):
                    continue
            except KeyboardInterrupt:
                pass
            with store.locked():
                restore_locked(store, driver, scope, token)
            print("已恢复原显示布局。")
            return 0


def main():
    if os.name == "nt":
        # Redirected output also carries Chinese names (e.g. older PowerShell).
        for stream in (sys.stdout, sys.stderr):
            if stream is not None and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        return command(sys.argv[1:])
    except (Exception, KeyboardInterrupt) as err:
        print(f"DeskOff · {err or '操作已取消。'}", file=sys.stderr)
        if sys.platform == "linux" and len(sys.argv) == 1 and sys.stdin.isatty():
            with contextlib.suppress(EOFError, KeyboardInterrupt):
                input("按回车关闭窗口。")
        return 1
