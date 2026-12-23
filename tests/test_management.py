"""Installer and option tests. All external commands are replaced by a stub."""

from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from gi.repository import GLib

SCRIPT = Path(__file__).resolve().parents[1] / "wemeet-niri.py"
APP = "com.tencent.wemeet"


class Options(unittest.TestCase):
    def setUp(self):
        self.change = runpy.run_path(str(SCRIPT))["window_option"]

    def test_only_monitor_or_default_from_wemeet(self):
        for app, original, expected in (
            (APP, None, 3), (APP, 1, 3), (APP, 2, 2), (APP, 3, 3), (APP, 4, 4),
            (APP, 5, 5), ("", 1, 1), ("com.tencent.wemeet2", 1, 1),
            ("org.example.Other", None, None), ("org.example.Other", 1, 1),
        ):
            with self.subTest(app=app, types=original):
                opts = {"multiple": GLib.Variant("b", False),
                        "cursor_mode": GLib.Variant("u", 2),
                        "nested": GLib.Variant("a(ut)", [(9, 2**48)])}
                if original is not None:
                    opts["types"] = GLib.Variant("u", original)
                args = GLib.Variant("(oosa{sv})", ("/req", "/sess", app, opts))
                result = self.change(args)
                self.assertEqual(result.unpack()[:3], args.unpack()[:3])
                self.assertEqual(result.unpack()[3].get("types"), expected)
                if expected == original:
                    self.assertIs(result, args)
                changed = GLib.VariantDict.new(result.get_child_value(3))
                for key in ("multiple", "cursor_mode", "nested"):
                    self.assertTrue(opts[key].equal(changed.lookup_value(key, None)))

    def test_unexpected_variant_type_is_untouched(self):
        opts = {"types": GLib.Variant("s", "1")}
        args = GLib.Variant("(oosa{sv})", ("/req", "/sess", APP, opts))
        self.assertIs(self.change(args), args)


class Management(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="wemeet test ")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(home), "XDG_CURRENT_DESKTOP": "niri",
            "XDG_DATA_HOME": str(home / "data"), "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_CONFIG_DIRS": str(home / "etc"),
        }, clear=True))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch("os.getuid", return_value=1000))
        self.tool = runpy.run_path(str(SCRIPT))
        self.env = self.tool["install"].__globals__
        self.calls = []
        self.enterContext(patch.dict(self.env, {"run": self.stub}))
        self.files = self.tool["files"]()
        for path in self.files:
            self.assertTrue(path.is_relative_to(home))
        self.cfg = home / "config/xdg-desktop-portal/portals.conf"
        self.cfg.parent.mkdir(parents=True)
        self.original = "[preferred]\norg.freedesktop.impl.portal.FileChooser=kde\n"
        self.cfg.write_text(self.original)
        self.install = self.tool["install"]
        self.uninstall = self.tool["uninstall"]

    def stub(self, *args, **kwargs):
        self.calls.append(args)
        if args[0] == "niri":
            return "[]"
        if args[-1] == "Selected":
            return "b true"
        if args[-1] == "AvailableSourceTypes":
            return "u 3"
        return ""

    def assert_clean(self):
        self.assertEqual(self.cfg.read_text(), self.original)
        self.assertFalse(any(path.exists() for path in self.files))

    def uninstall_from_copy(self):
        uninstall = runpy.run_path(str(self.tool["COPY"]))["uninstall"]
        with patch.dict(uninstall.__globals__, {"run": self.stub}):
            uninstall()

    def test_status_does_not_install(self):
        self.tool["status"]()
        self.assert_clean()
        self.assertFalse(any(cmd[0] == "systemctl" for cmd in self.calls))

    def test_leftover_route_blocks_status_and_install(self):
        route = self.tool["ROUTE"]
        route.parent.mkdir(parents=True)
        route.write_bytes(self.files[route])
        for action in (self.tool["status"], self.install):
            with self.assertRaisesRegex(RuntimeError, route.name):
                action()
        self.assertEqual(route.read_bytes(), self.files[route])
        self.assertFalse(self.calls)
        self.uninstall()
        self.assert_clean()

    def test_install_duplicate_uninstall(self):
        self.install()
        self.assertEqual(len(self.files), 5)
        for path, expected in self.files.items():
            self.assertEqual(path.read_bytes(), expected)
        self.assertIn(("systemctl", "--user", "restart", self.tool["XDP_UNIT"]), self.calls)
        with self.assertRaises(RuntimeError):
            self.install()
        self.uninstall_from_copy()
        self.uninstall()
        self.assert_clean()

    def test_failed_selection_rolls_back(self):
        with patch.dict(self.env, {"ready": lambda: False}), self.assertRaises(RuntimeError):
            self.install()
        self.assert_clean()

    def test_existing_portal_preferences(self):
        for key in ("default", self.tool["CAST"]):
            text = f"[preferred]\n{key}=kde\n"
            self.cfg.write_text(text)
            with self.assertRaises(RuntimeError):
                self.install()
            self.assertEqual(self.cfg.read_text(), text)
            self.assertFalse(any(p.exists() for p in self.files))

    def test_active_cast_blocks_changes(self):
        with patch.dict(self.env, {"live_casts": lambda: [{}]}):
            with self.assertRaises(RuntimeError):
                self.tool["status"]()
            with self.assertRaises(RuntimeError):
                self.install()
            self.assert_clean()
        self.install()
        with patch.dict(self.env, {"live_casts": lambda: [{}]}), self.assertRaises(RuntimeError):
            self.uninstall()
        self.assertTrue(all(p.exists() for p in self.files))

    def test_preserve_local_edits(self):
        self.install()
        route = self.tool["ROUTE"]
        route.write_text("custom")
        with self.assertRaises(RuntimeError):
            self.uninstall()
        self.assertEqual(route.read_text(), "custom")
        self.assertTrue(all(p.exists() for p in self.files))

    def test_edited_copy_cannot_delete_itself(self):
        self.install()
        copy = self.tool["COPY"]
        edited = copy.read_bytes() + b"\n# local edit\n"
        copy.write_bytes(edited)
        with self.assertRaises(RuntimeError):
            self.uninstall_from_copy()
        self.assertEqual(copy.read_bytes(), edited)
        self.assertTrue(all(p.exists() for p in self.files))

    def test_wrong_session_and_missing_window_support(self):
        with patch.dict(os.environ, XDG_CURRENT_DESKTOP="other"), self.assertRaises(RuntimeError):
            self.install()
        with patch.dict(self.env, {"get_prop": lambda *_: "u 1"}), self.assertRaises(RuntimeError):
            self.install()
        self.assert_clean()


if __name__ == "__main__":
    unittest.main(verbosity=2)
