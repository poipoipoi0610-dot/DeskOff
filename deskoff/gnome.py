"""GNOME Wayland. Mutter verifies and applies the full logical layout atomically."""
import json
from .layout import DisplayError, Layout, Output, View

INTERFACE = "org.gnome.Mutter.DisplayConfig"


def parse(state):
    serial, monitors, logical, props = state
    views, native = {}, {}
    for x, y, scale, rotation, primary, specs, _ in logical:
        if len(specs) != 1:
            raise DisplayError("请先在 GNOME 显示设置中将镜像显示改为扩展桌面。")
        views[tuple(specs[0])] = (x, y, scale, rotation, primary)
    outputs = []
    leases = []
    for spec, modes, options in monitors:
        port = spec[0]
        if options.get("is-for-lease"):
            leases.append(list(spec))
            continue
        key = json.dumps(list(spec), ensure_ascii=False, separators=(",", ":"))
        name = options.get("display-name") or spec[2] or port
        view = None
        if tuple(spec) in views:
            current = next((m for m in modes if m[6].get("is-current")), None)
            if current is None:
                raise DisplayError(f"Mutter 无法读取 {port} 的活动模式。")
            x, y, scale, rotation, primary = views[tuple(spec)]
            view = View(current[1], current[2], x, y, primary, rotation, scale,
                        mode=current[0], hz=current[3])
        native[key] = {"port": port, "modes": [list(m[:6]) for m in modes],
                       "options": {p: options[p] for p in ("is-underscanning", "color-mode")
                                   if p in options}}
        outputs.append(Output(key, f"{port} · {name}", view))
    if not outputs:
        raise DisplayError("Mutter 未报告任何可用显示器。")
    return Layout("gnome", outputs, {"heads": native, "serial": serial, "leases": leases,
                                     "layout-mode": props.get("layout-mode", 1),
                                     "can-set-layout-mode": props.get("supports-changing-layout-mode", False)})


class Gnome:
    name = "gnome"

    def __init__(self):
        try:
            from gi.repository import Gio, GLib
        except ImportError as err:
            raise DisplayError("GNOME Wayland 需要系统 Python 的 PyGObject，例如 python3-gi。") from err
        self.GLib = GLib
        self.Gio = Gio
        self.proxy = Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SESSION, Gio.DBusProxyFlags.DO_NOT_AUTO_START, None,
            INTERFACE, "/org/gnome/Mutter/DisplayConfig", INTERFACE, None)

    def call(self, name, args):
        return self.proxy.call_sync(name, args, self.Gio.DBusCallFlags.NONE, 12000, None)

    def read(self):
        return parse(self.call("GetCurrentState", None).unpack())

    def apply(self, baseline, wanted, *, check, restore):
        live = self.read().native
        variant = self.GLib.Variant
        logical = []
        for key, view in wanted.items():
            head = live["heads"].get(key)
            if not head:
                raise DisplayError("Mutter 找不到已配对的显示器，请检查连接。")
            choices = [m for m in head["modes"] if m[1:3] == [view.width, view.height]
                       and any(abs(s-view.scale) < 0.0001 for s in m[5])]
            if not choices:
                raise DisplayError(f"{head['port']} 缺少匹配的分辨率或缩放比例。")
            mode = min(choices, key=lambda m: (abs(m[3]-view.hz), m[0] != view.mode))
            if restore and abs(mode[3]-view.hz) > 0.12:
                raise DisplayError(f"{head['port']} 的原刷新率暂不可用。")
            opts = baseline.native["heads"][key]["options"]
            monitor_props = {}
            if "is-underscanning" in opts:
                monitor_props["underscanning"] = variant("b", opts["is-underscanning"])
            if "color-mode" in opts:
                monitor_props["color-mode"] = variant("u", opts["color-mode"])
            logical.append((view.x, view.y, view.scale, view.rotation, view.primary,
                            [(head["port"], mode[0], monitor_props)]))
        if not logical:
            raise DisplayError("远程布局中没有输出。")
        props = {}
        if live["can-set-layout-mode"]:
            props["layout-mode"] = variant("u", baseline.native["layout-mode"])
        if live["leases"]:
            props["monitors-for-lease"] = variant("a(ssss)", live["leases"])
        args = variant("(uua(iiduba(ssa{sv}))a{sv})",
                       (live["serial"], 0 if check else 1, logical, props))
        self.call("ApplyMonitorsConfig", args)
