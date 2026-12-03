"""Exercise the Windows backend across the actual ctypes buffer and header layouts."""
import ctypes as C
import sys
import unittest
from unittest.mock import patch
from deskoff import windows as w
from deskoff.layout import matches, remote_views


def put_number(pointer, value):
    C.cast(pointer, C.POINTER(w.U))[0] = value


def put_wide(field, text):
    raw = text.encode("utf-16-le")
    C.memmove(field, raw, len(raw))


class DesktopAPI:
    def __init__(self):
        self.routes = {}
        for index, label in enumerate(("panel", "side", "headless", "second-headless")):
            path = w.Path()
            path.source.id = path.target.id = index
            path.target.available = 1
            path.target.rotation = 1
            self.routes[label] = [path]
        physical = {"panel": w.View(1920, 1080, 0, 0, True, hz=60),
                    "side": w.View(1280, 720, -1280, 25, False, hz=60)}
        self.paths, self.modes = w.source_config(self.routes, physical, True)
        self.applied = []

    def configuration(self, flags):
        if flags == 2:
            return self.paths, self.modes
        active = {p.target.id: p for p in self.paths}
        available = [paths[0] for paths in self.routes.values()]
        return [active.get(p.target.id, p) for p in available], self.modes

    def GetDisplayConfigBufferSizes(self, flags, np, nm):
        paths, modes = self.configuration(flags)
        put_number(np, len(paths))
        put_number(nm, len(modes))
        return 0

    def QueryDisplayConfig(self, flags, np, paths, nm, modes, topology):
        sources, data = self.configuration(flags)
        for i, p in enumerate(sources):
            paths[i] = p
        for i, m in enumerate(data):
            modes[i] = m
        return 0

    def DisplayConfigGetDeviceInfo(self, pointer):
        header = C.cast(pointer, C.POINTER(w.Header)).contents
        if header.kind == 2:
            body = C.cast(pointer, C.POINTER(w.TargetName)).contents
            label = list(self.routes)[header.id]
            put_wide(body.friendly, label)
            put_wide(body.device, label)
            body.technology = 17 if header.id > 1 else 5
        elif header.kind == 1:
            body = C.cast(pointer, C.POINTER(w.SourceName)).contents
            put_wide(body.device, "DISPLAY" + str(header.id + 1))
        else:
            raise AssertionError(header.kind)
        return 0

    def SetDisplayConfig(self, np, paths, nm, modes, flags):
        self.applied.append(flags)
        if flags & w.APPLY:
            self.paths = (w.Path * np).from_buffer_copy(bytes(paths))
            self.modes = (w.Mode * nm).from_buffer_copy(bytes(modes))
        return 0


class CCDBufferTests(unittest.TestCase):
    def test_enumerate_validate_move_and_replay_exact_baseline(self):
        driver = object.__new__(w.Windows)
        driver.api = DesktopAPI()
        original = driver.read()
        self.assertIn("DISPLAY1", original.outputs[0].name)
        remote = remote_views(original, [["panel", "headless"], ["side", "second-headless"]])
        driver.apply(original, remote, check=True, restore=False)
        self.assertTrue(matches(driver.read(), original.active(), exact=True))
        driver.apply(original, remote, check=False, restore=False)
        self.assertTrue(matches(driver.read(), remote))
        with patch.object(w, "source_config", side_effect=AssertionError("expected exact replay")):
            driver.apply(original, original.active(), check=False, restore=True)
        self.assertTrue(matches(driver.read(), original.active(), exact=True))
        self.assertEqual(driver.api.applied, [w.VALIDATE|w.USE_SUPPLIED|w.ALLOW_CHANGES,
                                               w.APPLY|w.USE_SUPPLIED|w.ALLOW_CHANGES,
                                               w.APPLY|w.USE_SUPPLIED])

    @unittest.skipUnless(sys.platform == "win32", "requires a Windows console desktop")
    def test_native_console_accepts_its_current_layout_without_changing_it(self):
        driver = w.Windows()
        try:
            layout = driver.read()
        except w.DisplayError as error:
            if "控制台" in str(error):
                self.skipTest(str(error))
            raise
        if not layout.active():
            self.skipTest("no active display in this Windows session")
        driver.apply(layout, layout.active(), check=True, restore=True)
        self.assertTrue(matches(driver.read(), layout.active(), exact=True))
