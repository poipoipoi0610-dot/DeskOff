import ctypes as C
from dataclasses import replace
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from deskoff import gnome, windows, x11
from deskoff.layout import DisplayError, Layout, Output, View, matches, remote_views
from deskoff.session import enter_locked, restore_locked
from deskoff.store import Store


def screens():
    a = View(1920, 1080, 0, 0, True, hz=144.)
    b = View(1280, 1024, 1920, 120, False, hz=60.)
    return Layout("gnome", [Output("a", "Desk", a), Output("b", "Side", b),
                            Output("v", "Virtual 1"), Output("w", "Virtual 2")], {})


PAIRS = [["a", "v"], ["b", "w"]]


class MemoryDesktop:
    name = "gnome"

    def __init__(self):
        self.layout = screens()
        self.fail_remote = self.fail_restore = False

    def read(self):
        return self.layout

    def apply(self, baseline, wanted, *, check, restore):
        if check:
            return
        if restore and self.fail_restore:
            raise DisplayError("monitor disconnected")
        self.layout = Layout(baseline.backend, [replace(o, view=wanted.get(o.id))
                              for o in baseline.outputs], baseline.native)
        if not restore and self.fail_remote:
            raise DisplayError("failure after the server changed the outputs")


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store, self.driver = Store(Path(tmp.name)), MemoryDesktop()
        self.guard = Mock(stdin=io.BytesIO())
        self.enter = lambda: enter_locked(self.store, self.driver, "seat", PAIRS, lambda _: self.guard)

    def test_dual_monitor_roundtrip(self):
        original = self.driver.read()
        self.enter()
        self.assertTrue(matches(self.driver.read(), remote_views(original, PAIRS)))
        self.assertEqual(self.driver.read().active()["w"].y, 120)
        self.assertTrue(restore_locked(self.store, self.driver, "seat"))
        self.assertTrue(matches(self.driver.read(), original.active(), exact=True))
        self.assertFalse(self.store.journal.exists())

    def test_restore_when_last_virtual_output_has_disappeared(self):
        self.enter()
        self.driver.layout.outputs = [replace(o, view=None) for o in screens().outputs[:2]]
        self.assertTrue(restore_locked(self.store, self.driver, "seat"))
        self.assertTrue(matches(self.driver.read(), screens().active(), exact=True))

    def test_partial_apply_rolls_back(self):
        self.driver.fail_remote = True
        with self.assertRaises(DisplayError):
            self.enter()
        self.assertTrue(matches(self.driver.read(), screens().active()))
        self.assertFalse(self.store.journal.exists())
        self.assertTrue(self.guard.stdin.closed)

    def test_failed_restore_retries_and_old_guard_cannot_touch_new_session(self):
        self.enter()
        self.driver.fail_restore = True
        with self.assertRaises(DisplayError):
            restore_locked(self.store, self.driver, "seat")
        self.assertTrue(self.store.journal.exists())
        self.assertFalse(restore_locked(self.store, self.driver, "seat", "stale-token"))
        self.assertEqual(set(self.driver.read().active()), {"v", "w"})
        self.driver.fail_restore = False
        self.assertTrue(restore_locked(self.store, self.driver, "seat"))

    def test_wrong_session_and_second_off_preserve_snapshot(self):
        self.enter()
        journal = self.store.journal.read_bytes()
        for fn in (self.enter, lambda: restore_locked(self.store, self.driver, "other-seat")):
            with self.assertRaises(DisplayError):
                fn()
        self.assertEqual(journal, self.store.journal.read_bytes())

    def test_invalid_pairings(self):
        for pairs in ([], [["a", "a"]], [["a", "v"], ["b", "v"]],
                      [["a", "q"], ["b", "w"]], [["a", "v"]]):
            with self.subTest(pairs=pairs), self.assertRaises(DisplayError):
                remote_views(screens(), pairs)

    def test_linux_reanchors_desktop_if_virtual_was_on_left(self):
        layout = screens()
        for key in ("a", "b"):
            layout.active()[key].x += 1920
        layout.outputs[2].view = View(1920, 1080, 0, 0, False)
        remote = remote_views(layout, PAIRS)
        self.assertEqual((remote["v"].x, remote["w"].x), (0, 1920))
        self.assertEqual(layout.active()["a"].x, 1920)


XR = """Screen 0: minimum 1 x 1, current 1080 x 1920, maximum 8192 x 8192
DP-1 connected primary 1080x1920+0+0 (0x48) left X and Y axis (normal left inverted right x axis y axis) 520mm x 320mm
    Transform: 1.000000 0.000000 0.000000
               0.000000 1.000000 0.000000
               0.000000 0.000000 1.000000
    EDID:
        00ffffffffffff001111111111111111
  full-hd (0x48) 148.500MHz +HSync *current +preferred
        h: width  1920 start 2008 end 2052 total 2200 skew 0 clock 67.5KHz
        v: height 1080 start 1084 end 1089 total 1125 clock 60.0Hz
VIRTUAL1 disconnected (normal left inverted right x axis y axis)
  1920x1080 (0x49) 148.500MHz +HSync
        h: width  1920 start 2008 end 2052 total 2200 skew 0 clock 67.5KHz
        v: height 1080 start 1084 end 1089 total 1125 clock 60.0Hz
DP-2 disconnected (normal left inverted right x axis y axis)
"""


class X11Tests(unittest.TestCase):
    def test_custom_mode_edid_reflection_and_no_side_effect_in_dryrun(self):
        layout = x11.parse(XR)
        p, v = layout.outputs
        self.assertTrue(p.id.startswith("DP-1@"))
        self.assertEqual((p.view.rotation, p.view.reflect, p.view.mode), (1, "xy", "full-hd"))
        wanted = remote_views(layout, [[p.id, v.id]])
        with patch.object(x11, "xrandr", return_value=XR) as call:
            x11.X11().apply(layout, wanted, check=True, restore=False)
            cmd = call.call_args.args[0]
            self.assertEqual(cmd[:5], ["--dryrun", "--output", "VIRTUAL1", "--mode", "1920x1080"])
            self.assertNotIn("--primary", cmd)
            self.assertNotIn("--noprimary", cmd)
            self.assertIn("--off", cmd)

    def test_mode_missing_is_rejected_before_any_mutation(self):
        layout = x11.parse(XR)
        with patch.object(x11, "xrandr", return_value=XR) as call, self.assertRaises(DisplayError):
            x11.X11().apply(layout, {"VIRTUAL1": View(4096, 2160, 0, 0, True)}, check=False, restore=False)
        self.assertEqual(call.call_count, 1)


class GnomeTests(unittest.TestCase):
    def test_mutter_mode_selection_scale_and_temporary_method(self):
        specs = [("DP-1", "ABC", "Panel", "1"), ("Virtual-1", "VMM", "Head", "2")]
        modes = [("panel60", 1920, 1080, 60., 1., [1., 1.25], {"is-current": True}),
                 ("virtual75", 1920, 1080, 75., 1., [1., 1.25], {})]
        monitors = [(s, [m], {}) for s, m in zip(specs, modes)]
        layout = gnome.parse((8, monitors, [(0, 0, 1.25, 1, True, [specs[0]], {})], {}))
        source, target = layout.outputs
        driver = object.__new__(gnome.Gnome)
        driver.read = lambda: layout
        driver.GLib = Mock(Variant=lambda _sig, value: value)
        driver.call = Mock()
        driver.apply(layout, remote_views(layout, [[source.id, target.id]]), check=False, restore=False)
        name, (serial, method, heads, _) = driver.call.call_args.args
        self.assertEqual((name, serial, method), ("ApplyMonitorsConfig", 8, 1))
        self.assertEqual(heads, [(0, 0, 1.25, 1, True, [("Virtual-1", "virtual75", {})])])


class WindowsTests(unittest.TestCase):
    @staticmethod
    def path(source, target, active=False):
        p = windows.Path()
        p.source.id, p.target.id, p.flags = source, target, int(active)
        return p

    def test_win32_abi_and_offsets(self):
        self.assertEqual([C.sizeof(t) for t in (windows.Path, windows.Mode, windows.TargetName)],
                         [72, 64, 420])
        self.assertEqual((windows.Path.flags.offset, windows.Mode.data.offset,
                          windows.TargetName.device.offset), (68, 16, 164))

    def test_independent_paths_and_negative_coordinate(self):
        p00, p10, p01 = self.path(0, 0, True), self.path(1, 0), self.path(0, 1)
        routes = {"v": [p00, p10], "w": [p01]}
        wanted = {"v": View(1920, 1080, 0, 0, True), "w": View(1280, 1024, -1280, 30, False, 1)}
        paths, modes = windows.source_config(routes, wanted, False)
        self.assertEqual([p.source.id for p in paths], [1, 0])
        self.assertEqual((modes[1].data.source.x, paths[1].target.rotation), (-1280, 2))
        self.assertEqual(bytes(windows.decoded(windows.Mode, windows.encoded(modes))), bytes(modes))
        with self.assertRaises(DisplayError):
            windows.source_config({"v": [p00], "w": [p01]}, wanted, False)

    def test_exact_restore_and_temporary_flags(self):
        p = self.path(0, 1, True)
        m = windows.Mode()
        native = {"keys": ["p"], "paths": windows.encoded((windows.Path*1)(p)),
                  "modes": windows.encoded((windows.Mode*1)(m))}
        layout = Layout("windows", [Output("p", "Panel", View(1920,1080,0,0,True))], native)
        driver = object.__new__(windows.Windows)
        driver.available = lambda: ({"p": [p]}, {})
        driver.api = Mock()
        driver.api.SetDisplayConfig.return_value = 0
        driver.apply(layout, layout.active(), check=False, restore=True)
        self.assertEqual(driver.api.SetDisplayConfig.call_args.args[-1], windows.USE_SUPPLIED | windows.APPLY)
