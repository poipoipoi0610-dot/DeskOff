"""XRandR 1.3+, using one xrandr invocation per complete topology."""
import hashlib
import os
import re
import subprocess
from .layout import DisplayError, Layout, Output, View


IDENTITY = (1., 0., 0., 0., 1., 0., 0., 0., 1.)
ROTATIONS = ("normal", "left", "inverted", "right")


def xrandr(args):
    result = subprocess.run(["xrandr", *args], env=dict(os.environ, LC_ALL="C"),
                            capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise DisplayError(result.stderr.strip() or "xrandr 无法访问当前显示会话。")
    return result.stdout


def parse(text):
    outputs, modes, ports = [], {}, {}
    blocks = re.split(r"(?m)(?=^\S)", text)
    for block in blocks:
        lines = block.splitlines()
        if not lines:
            continue
        header = re.match(r"^(\S+) (connected|disconnected|unknown connection)\b(.*)", lines[0])
        if not header:
            continue
        port, status, tail = header.groups()
        pos = re.search(r"\b(\d+)x(\d+)([+-]\d+)([+-]\d+)", tail)
        # Some Xorg drivers expose usable VIRTUAL outputs as 'disconnected'
        # with explicit modelines. Keep them when the server advertises a mode.
        timing = re.compile(r"(?m)^  (\S+)\s+\(0x[0-9a-fA-F]+\)[^\n]*\n"
                            r"\s+h:\s+width\s+(\d+)[^\n]*\n"
                            r"\s+v:\s+height\s+(\d+)[^\n]*?clock\s+([\d.]+)Hz")
        available = []
        current = None
        for match in timing.finditer(block):
            name, width, height, hz = match.groups()
            item = [name, int(width), int(height), float(hz)]
            available.append(item)
            if "*current" in match[0].splitlines()[0]:
                current = item
        if status != "connected" and not (pos or available):
            continue
        edid = re.search(r"(?m)^\s*EDID:\s*\n((?:[ \t]+[A-Fa-f0-9]{32}[ \t]*(?:\n|$))+)", block)
        digest = hashlib.sha256("".join(edid[1].split()).lower().encode()).hexdigest()[:16] if edid else ""
        key = port + ("@" + digest if digest else "")
        view = None
        if pos:
            if current is None:
                raise DisplayError(f"无法读取 {port} 的活动模式。")
            orientation = re.sub(r"^\s*\(0x[0-9a-fA-F]+\)", "", tail[pos.end():])
            orientation = orientation.split("(", 1)[0].lower()
            rotation = next((i for i, s in enumerate(ROTATIONS) if s in orientation.split()), 0)
            reflect = "".join(axis for axis in ("x", "y") if axis in orientation.split()) or "normal"
            matrix = re.search(r"Transform:\s*((?:-?[\d.]+\s+){8}-?[\d.]+)", block)
            values = tuple(round(float(n), 6) for n in matrix[1].split()) if matrix else IDENTITY
            if re.search(r"\bpanning\s+[1-9]\d*x", tail, re.I):
                raise DisplayError(f"{port} 启用了 XRandR panning，恢复前请使用固定桌面。")
            view = View(current[1], current[2], int(pos[3]), int(pos[4]), "primary" in tail.split(),
                        rotation, reflect=reflect, matrix=values, mode=current[0], hz=current[3])
        outputs.append(Output(key, port, view))
        ports[key], modes[key] = port, available
    if not outputs:
        raise DisplayError("XRandR 未报告任何可用输出，请在本机 X11 图形会话中运行。")
    return Layout("x11", outputs, {"ports": ports, "modes": modes})


class X11:
    name = "x11"

    def read(self):
        return parse(xrandr(["--verbose"]))

    def apply(self, baseline, wanted, *, check, restore):
        live = self.read()
        ports = live.native["ports"]
        if not wanted or wanted.keys() - ports.keys():
            raise DisplayError("XRandR 无法找到所需输出。")
        args = ["--dryrun"] if check else []
        for key, view in wanted.items():
            choices = [m for m in live.native["modes"][key] if m[1:3] == [view.width, view.height]]
            if not choices:
                raise DisplayError(f"{ports[key]} 缺少 {view.width}×{view.height} 模式。")
            best = min(choices, key=lambda m: (abs(m[3]-view.hz), m[0] != view.mode))
            if restore and abs(best[3] - view.hz) > 0.12:
                raise DisplayError(f"{ports[key]} 的原刷新率暂不可用。")
            args += ["--output", ports[key], "--mode", best[0], "--rate", str(best[3]),
                     "--pos", f"{view.x}x{view.y}", "--rotate", ROTATIONS[view.rotation],
                     "--reflect", view.reflect]
            # Avoid requesting even an identity transform on CRTCs that lack transforms.
            current = live.active().get(key)
            if tuple(view.matrix) != IDENTITY or (current and tuple(current.matrix) != IDENTITY):
                args += ["--transform", ",".join(str(n) for n in view.matrix)]
            if view.primary and not check:
                args += ["--primary"]
        for key in live.active().keys() - wanted.keys():
            args += ["--output", ports[key], "--off"]
        # Some xrandr versions send SetOutputPrimary even during --dryrun.
        if not check and not any(v.primary for v in wanted.values()):
            args += ["--noprimary"]
        xrandr(args)
