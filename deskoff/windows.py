"""Win32 Connecting and Configuring Displays (CCD). All configurations are temporary."""
import base64
import ctypes as C
from collections import defaultdict
from .layout import DisplayError, Layout, Output, View

U, I = C.c_uint32, C.c_int32
INVALID = 0xffffffff
ACTIVE = 1
USE_SUPPLIED, VALIDATE, APPLY, ALLOW_CHANGES = 0x20, 0x40, 0x80, 0x400


class Luid(C.Structure):
    _fields_ = [("low", U), ("high", I)]


class Rational(C.Structure):
    _fields_ = [("num", U), ("den", U)]


class Source(C.Structure):
    _fields_ = [("adapter", Luid), ("id", U), ("mode", U), ("status", U)]


class Target(C.Structure):
    _fields_ = [("adapter", Luid), ("id", U), ("mode", U), ("technology", U),
                ("rotation", U), ("scaling", U), ("rate", Rational), ("scan", U),
                ("available", I), ("status", U)]


class Path(C.Structure):
    _fields_ = [("source", Source), ("target", Target), ("flags", U)]


class SourceMode(C.Structure):
    _fields_ = [("width", U), ("height", U), ("pixel", U), ("x", I), ("y", I)]


class ModeData(C.Union):
    _fields_ = [("source", SourceMode), ("signal", C.c_uint64 * 6)]


class Mode(C.Structure):
    _fields_ = [("kind", U), ("id", U), ("adapter", Luid), ("data", ModeData)]


class Header(C.Structure):
    _fields_ = [("kind", U), ("length", U), ("adapter", Luid), ("id", U)]


class SourceName(C.Structure):
    _fields_ = [("header", Header), ("device", C.c_uint16 * 32)]


class TargetName(C.Structure):
    _fields_ = [("header", Header), ("flags", U), ("technology", U),
                ("maker", C.c_uint16), ("product", C.c_uint16), ("connector", U),
                ("friendly", C.c_uint16 * 64), ("device", C.c_uint16 * 128)]


def wide(chars):
    return bytes(chars).decode("utf-16-le").partition("\0")[0]


def source_key(path):
    s = path.source
    return (s.adapter.low, s.adapter.high, s.id)


def choose_paths(groups, keys):
    # Distinct sources are required for independent extended desktops. Reassign
    # earlier choices when an inactive target can only use an occupied source.
    owners, assigned = {}, {}

    def choose(key, visited):
        for path in sorted(groups.get(key, []), key=lambda p: not (p.flags & ACTIVE)):
            source = source_key(path)
            if source in visited:
                continue
            visited.add(source)
            if source not in owners or choose(owners[source], visited):
                owners[source], assigned[key] = key, path
                return True
        return False

    for key in keys:
        if not choose(key, set()):
            raise DisplayError("驱动未提供足够的独立显示路径。请检查虚拟屏数量和扩展模式。")
    return assigned


def source_config(groups, wanted, restore):
    paths, modes = [], []
    keys = sorted(wanted, key=lambda key: not wanted[key].primary)
    assigned = choose_paths(groups, keys)
    for key in keys:
        p = Path.from_buffer_copy(assigned[key])
        v = wanted[key]
        m = Mode()
        m.kind, m.id, m.adapter = 1, p.source.id, p.source.adapter
        m.data.source = SourceMode(v.width, v.height, 4, v.x, v.y)
        p.flags, p.source.mode, p.target.mode = ACTIVE, len(modes), INVALID
        p.source.status = p.target.status = 0
        p.target.rotation, p.target.scaling, p.target.scan = v.rotation + 1, 128, 0
        p.target.rate = Rational(round(v.hz * 1000), 1000) if restore and v.hz else Rational()
        paths.append(p)
        modes.append(m)
    return (Path * len(paths))(*paths), (Mode * len(modes))(*modes)


def encoded(array):
    return base64.b64encode(bytes(array)).decode("ascii")


def decoded(structure, data):
    raw = base64.b64decode(data, validate=True)
    if not raw or len(raw) % C.sizeof(structure):
        raise DisplayError("恢复快照中的 Windows 显示记录不完整。")
    return (structure * (len(raw) // C.sizeof(structure))).from_buffer_copy(raw)


class Windows:
    name = "windows"

    def __init__(self):
        self.api = C.WinDLL("user32", use_last_error=True)
        self.api.GetDisplayConfigBufferSizes.argtypes = [U, C.POINTER(U), C.POINTER(U)]
        self.api.QueryDisplayConfig.argtypes = [U, C.POINTER(U), C.POINTER(Path), C.POINTER(U),
                                                C.POINTER(Mode), C.c_void_p]
        self.api.DisplayConfigGetDeviceInfo.argtypes = [C.POINTER(Header)]
        self.api.SetDisplayConfig.argtypes = [U, C.POINTER(Path), U, C.POINTER(Mode), U]

    @staticmethod
    def error(code):
        if code == 5:
            return DisplayError("Windows 拒绝访问控制台显示配置。请在共享本机桌面的会话中运行。")
        return DisplayError(f"Windows 显示配置错误 {code}，{C.FormatError(code).strip()}")

    def query(self, flags):
        for _ in range(6):
            np, nm = U(), U()
            rc = self.api.GetDisplayConfigBufferSizes(flags, C.byref(np), C.byref(nm))
            if rc:
                raise self.error(rc)
            paths = (Path * max(1, np.value))()
            modes = (Mode * max(1, nm.value))()
            rc = self.api.QueryDisplayConfig(flags, C.byref(np), paths, C.byref(nm), modes, None)
            if rc == 122:  # ERROR_INSUFFICIENT_BUFFER after hotplug
                continue
            if rc:
                raise self.error(rc)
            return (Path * np.value)(*paths[:np.value]), (Mode * nm.value)(*modes[:nm.value])
        raise DisplayError("Windows 的显示布局正在变化，请稍后重试。")

    def identity(self, p):
        name = TargetName()
        name.header = Header(2, C.sizeof(name), p.target.adapter, p.target.id)
        rc = self.api.DisplayConfigGetDeviceInfo(C.byref(name.header))
        if rc:
            raise self.error(rc)
        device = wide(name.device).casefold()
        if not device:
            raise DisplayError("该显示输出没有稳定的设备路径。")
        label = wide(name.friendly) or "显示器"
        kind = {5: "HDMI", 10: "DP", 11: "eDP", 16: "间接显示",
                17: "虚拟显示", 0x80000000: "内置"}.get(name.technology, "输出")
        return device, f"{label} · {kind} · {p.target.id}"

    def available(self):
        groups, names, cache = defaultdict(list), {}, {}
        for p in self.query(1)[0]:
            if not p.target.available and not p.flags & ACTIVE:
                continue
            target = (p.target.adapter.low, p.target.adapter.high, p.target.id)
            if target not in cache:
                try:
                    cache[target] = self.identity(p)
                except DisplayError:
                    if p.flags & ACTIVE:
                        raise
                    continue
            key, label = cache[target]
            groups[key].append(p)
            names[key] = label
        return groups, names

    def read(self):
        _, names = self.available()
        paths, modes = self.query(2)
        views, keys = {}, []
        for p in paths:
            key, label = self.identity(p)
            if key in views:
                raise DisplayError("Windows 报告了重复的活动显示路径，请先选择扩展桌面。")
            source_name = SourceName()
            source_name.header = Header(1, C.sizeof(source_name), p.source.adapter, p.source.id)
            if self.api.DisplayConfigGetDeviceInfo(C.byref(source_name.header)) == 0:
                label += " · " + wide(source_name.device).split(chr(92))[-1]
            names[key] = label
            if p.source.mode >= len(modes) or modes[p.source.mode].kind != 1:
                raise DisplayError("Windows 未返回活动输出的桌面模式。")
            s = modes[p.source.mode].data.source
            r = p.target.rate
            views[key] = View(s.width, s.height, s.x, s.y, (s.x, s.y) == (0, 0),
                              p.target.rotation - 1, hz=r.num / r.den if r.den else 0)
            keys.append(key)
        if not names:
            raise DisplayError("Windows 控制台没有可用的显示输出。")
        native = {"paths": encoded(paths), "modes": encoded(modes), "keys": keys}
        return Layout(self.name, [Output(k, n, views.get(k)) for k, n in names.items()], native)

    def apply(self, baseline, wanted, *, check, restore):
        groups, _ = self.available()
        if not wanted or wanted.keys() - groups.keys():
            raise DisplayError("Windows 找不到布局所需的显示器，请检查驱动或显示器连接。")
        flags = USE_SUPPLIED | (VALIDATE if check else APPLY)
        if restore:
            paths = decoded(Path, baseline.native["paths"])
            modes = decoded(Mode, baseline.native["modes"])
            # Adapter LUIDs may change across boots. Confirm each saved route
            # still belongs to the saved monitor before replaying raw CCD data.
            exact = len(paths) == len(baseline.native["keys"]) and all(
                any(source_key(q) == source_key(p) and bytes(q.target.adapter) == bytes(p.target.adapter)
                    and q.target.id == p.target.id for q in groups[k])
                for p, k in zip(paths, baseline.native["keys"]))
            if exact and self.api.SetDisplayConfig(len(paths), paths, len(modes), modes, flags) == 0:
                return
        paths, modes = source_config(groups, wanted, restore)
        rc = self.api.SetDisplayConfig(len(paths), paths, len(modes), modes, flags | ALLOW_CHANGES)
        if rc:
            raise self.error(rc)
