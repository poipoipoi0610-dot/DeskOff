"""The public layout is independent of display server handles and enumeration order."""
from dataclasses import asdict, dataclass, replace
from typing import Optional


class DisplayError(RuntimeError):
    pass


@dataclass
class View:
    width: int
    height: int
    x: int
    y: int
    primary: bool
    rotation: int = 0
    scale: float = 1.0
    reflect: str = "normal"
    matrix: tuple = ()
    mode: str = ""
    hz: float = 0.0

    def geometry(self):
        return (self.width, self.height, self.x, self.y, self.primary, self.rotation,
                round(self.scale, 4), self.reflect, tuple(self.matrix))


@dataclass
class Output:
    id: str
    name: str
    view: Optional[View] = None


@dataclass
class Layout:
    backend: str
    outputs: list
    native: dict

    def active(self):
        return {o.id: o.view for o in self.outputs if o.view is not None}

    def dump(self):
        return asdict(self)

    @classmethod
    def load(cls, data):
        outputs = [Output(o["id"], o["name"], View(**o["view"]) if o["view"] else None)
                   for o in data["outputs"]]
        return cls(data["backend"], outputs, data["native"])


def remote_views(layout, pairs):
    if not pairs:
        raise DisplayError("请先运行 setup，把实体屏与远程输出一一配对。")
    sources, targets = zip(*pairs)
    if (len(set(sources)) != len(sources) or len(set(targets)) != len(targets)
            or set(sources) & set(targets)):
        raise DisplayError("每个输出只能配对一次，实体屏和远程输出须分别选择。")
    active = layout.active()
    known = {o.id for o in layout.outputs}
    if set(sources) - active.keys() or set(targets) - known:
        raise DisplayError("已配对的实体屏未启用或远程输出已断开。请检查连接，再运行 list 或 setup。")
    if active.keys() - set(sources) - set(targets):
        raise DisplayError("发现未配对的活动输出。请运行 setup 将每块实体屏配对。")
    if len({(v.x, v.y) for v in active.values()}) != len(active):
        raise DisplayError("请先在系统显示设置中将镜像显示改为扩展桌面。")
    if not any(active[s].primary for s in sources) and any(v.primary for v in active.values()):
        raise DisplayError("请先在系统显示设置中将一块实体屏设为主屏。")
    result = {target: active[source] for source, target in pairs}
    if layout.backend in ("x11", "gnome"):
        # RandR and Mutter anchor the remaining desktop at its upper left.
        left = min(v.x for v in result.values())
        top = min(v.y for v in result.values())
        result = {k: replace(v, x=v.x-left, y=v.y-top) for k, v in result.items()}
    return result


def matches(actual, expected, exact=False):
    active = actual.active()
    if active.keys() != expected.keys():
        return False
    for key, view in expected.items():
        live = active[key]
        if live.geometry() != view.geometry():
            return False
        if exact and view.hz and live.hz and abs(live.hz - view.hz) > 0.12:
            return False
    return bool(expected)
