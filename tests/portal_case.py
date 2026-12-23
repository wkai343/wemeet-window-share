"""D-Bus exercises on a private bus. Invoke via run_bus.py only."""

from contextlib import contextmanager
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
import unittest

from gi.repository import Gio, GLib

HOME = Path.home()
if not (HOME == Path.cwd() and HOME.name.startswith("wemeet-bus-")
        and (HOME / "session.conf").is_file()
        and os.getenv("DBUS_SESSION_BUS_ADDRESS")
        and not any(os.getenv(k) for k in ("DISPLAY", "WAYLAND_DISPLAY", "NIRI_SOCKET"))):
    sys.exit("Run tests/run_bus.py to create the isolated environment first.")

TOOL = HOME / "data/wemeet-niri/wemeet-niri.py"
APP = "com.tencent.wemeet"
BASE = "/org/freedesktop/portal/desktop"
FRONT = "org.freedesktop.portal.Desktop"
PUBLIC = "org.freedesktop.portal.ScreenCast"
IMPL = "org.freedesktop.impl.portal."
BACKEND = IMPL + "desktop.wemeetniri"
GNOME = IMPL + "desktop.gnome"
CAST, SESSION, REQUEST = (IMPL + s for s in ("ScreenCast", "Session", "Request"))
DBUS = "org.freedesktop.DBus"
EVENTS = HOME / "events"
V = GLib.Variant
NONE = Gio.DBusCallFlags.NONE
conn = Gio.bus_get_sync(Gio.BusType.SESSION)


def call(dest, path, iface, method, args=None):
    return conn.call_sync(dest, path, iface, method, args, None, NONE, 5000, None).unpack()


def daemon(method, sig, *values):
    return call(DBUS, "/org/freedesktop/DBus", DBUS, method, V(sig, values))[0]


def claim(name):
    if daemon("RequestName", "(su)", name, 4) != 1:
        raise RuntimeError(f"Unexpected owner of {name}")


def prop(dest, iface, key):
    return call(dest, BASE, "org.freedesktop.DBus.Properties",
                "Get", V("(ss)", (iface, key)))[0]


def wait_until(condition):
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + 6
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Timed out waiting for a D-Bus event")
        ctx.iteration(False)
        time.sleep(0.005)


def events():
    return EVENTS.read_text().splitlines() if EVENTS.exists() else []


@contextmanager
def child(*args):
    proc = subprocess.Popen(args)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def mock_gnome():
    """Report only synthetic metadata. There is no real dialog or PipeWire stream."""
    interface = runpy.run_path(str(TOOL))["interface"]
    registered = {}

    def record(*fields):
        with EVENTS.open("a") as out:
            print(*fields, file=out)

    def properties(bus, sender, path, iface, key):
        return V("u", {"AvailableSourceTypes": 7, "AvailableCursorModes": 7, "version": 5}[key])

    def register(path, iface):
        registered[path] = conn.register_object(path, interface(iface), invoke, properties, None)

    def invoke(bus, sender, path, iface, method, args, reply):
        if iface in (SESSION, REQUEST):
            record("close", iface.split(".")[-1], path.rsplit("/", 1)[-1])
            reply.return_value(V("()", ()))
            conn.unregister_object(registered.pop(path))
            return

        req, session, app = args.unpack()[:3]
        if method == "CreateSession":
            register(session, SESSION)
        elif method == "SelectSources":
            opts = args.unpack()[-1]
            record("select", app, opts.get("types", "default"),
                   opts.get("multiple"), opts.get("cursor_mode"))
            if req.endswith("deferred"):
                def done():
                    record("selection-finished")
                    reply.return_value(V("(ua{sv})", (0, {})))
                    return GLib.SOURCE_REMOVE
                GLib.timeout_add(75, done)
                return
            if req.endswith("reject"):
                reply.return_value(V("(ua{sv})", (2, {})))
                return
        elif method == "Start":
            record("start", req.rsplit("/", 1)[-1])
            if req.endswith("hold"):
                register(req, REQUEST)
                return
            if req.endswith("decline"):
                reply.return_value(V("(ua{sv})", (1, {})))
                return
            if req.endswith("ended"):
                def end():
                    conn.emit_signal(None, session, SESSION, "Closed", V("()", ()))
                    conn.unregister_object(registered.pop(session))
                    return GLib.SOURCE_REMOVE
                GLib.timeout_add(100, end)
            metadata = {"size": V("(ii)", (1024, 768)), "source_type": V("u", 2)}
            streams = V("a(ua{sv})", [(123, metadata)])
            reply.return_value(V("(ua{sv})", (0, {"streams": streams})))
            return
        reply.return_value(V("(ua{sv})", (0, {})))

    register(BASE, CAST)
    claim(GNOME)
    GLib.MainLoop().run()


def request(tag):
    return BASE + "/request/test/" + tag


def session(key):
    return BASE + "/session/test/" + key


def cast(method, key, tag, app=APP, types=None):
    opts = {"multiple": V("b", False), "cursor_mode": V("u", 2)}
    if types is not None:
        opts["types"] = V("u", types)
    fields = (request(tag), session(key), app)
    if method == "Start":
        args = V("(oossa{sv})", (*fields, "", {}))
    else:
        args = V("(oosa{sv})", (*fields, opts if method == "SelectSources" else {}))
    return call(BACKEND, BASE, CAST, method, args)


class BackendTests(unittest.TestCase):
    def create(self, key, app=APP):
        self.assertEqual(cast("CreateSession", key, "create" + key, app), (0, {}))

    def close(self, key):
        call(BACKEND, session(key), SESSION, "Close")
        self.assertIn("close Session " + key, events())

    def test_backend_properties(self):
        self.assertEqual(prop(BACKEND, CAST, "version"), 5)
        self.assertEqual(prop(BACKEND, CAST, "AvailableCursorModes"), 7)
        self.assertTrue(prop(BACKEND, "local.WemeetNiri.Status", "Selected"))

    def test_calls_require_the_portal(self):
        # A second connection on this private bus is not the frontend.
        flags = Gio.DBusConnectionFlags
        peer = Gio.DBusConnection.new_for_address_sync(
            os.environ["DBUS_SESSION_BUS_ADDRESS"],
            flags.MESSAGE_BUS_CONNECTION | flags.AUTHENTICATION_CLIENT, None, None)
        self.addCleanup(peer.close_sync, None)
        args = V("(oosa{sv})", (request("other"), session("other"), APP, {}))
        with self.assertRaises(GLib.Error) as err:
            peer.call_sync(BACKEND, BASE, CAST, "CreateSession", args,
                           None, NONE, 3000, None)
        self.assertEqual(Gio.DBusError.get_remote_error(err.exception),
                         "org.freedesktop.DBus.Error.AccessDenied")

    def test_two_pending_selections_keep_their_options(self):
        self.create("first")
        self.create("second")
        cast("SelectSources", "first", "firstreq", types=1)
        cast("SelectSources", "second", "secondreq", types=2)
        before = len(events())
        for key in ("second", "first"):
            self.assertEqual(cast("Start", key, key)[0], 0)
        self.assertEqual(events()[before:], [
            f"select {APP} 2 False 2", "start second",
            f"select {APP} 3 False 2", "start first",
        ])
        self.close("first")
        self.close("second")

    def test_source_types_and_response_metadata(self):
        for i, (app, types, expected) in enumerate((
            (APP, 1, 3), (APP, None, 3), (APP, 2, 2), (APP, 3, 3), (APP, 4, 4),
            ("org.example.Other", 1, 1), ("org.example.Other", None, "default"),
            (APP + "2", 1, 1),
        )):
            key = f"type{i}"
            with self.subTest(app=app, types=types):
                self.create(key, app)
                before = len(events())
                self.assertEqual(cast("SelectSources", key, "sel" + key, app, types), (0, {}))
                self.assertEqual(len(events()) - before, int(app != APP))
                res = cast("Start", key, key, app)
                self.assertEqual(events()[before], f"select {app} {expected} False 2")
                metadata = {"size": (1024, 768), "source_type": 2}
                self.assertEqual(res, (0, {"streams": [(123, metadata)]}))
                self.close(key)

    def test_immediate_start_waits_for_gnome(self):
        for i in range(8):
            key = f"quick{i}"
            self.create(key)
            self.assertEqual(cast("SelectSources", key, "deferred", types=1), (0, {}))
            self.assertEqual(cast("Start", key, key)[0], 0)
            self.assertEqual(events()[-2:], ["selection-finished", "start " + key])
            self.close(key)

    def test_selection_failure_prevents_start(self):
        self.create("denied")
        self.assertEqual(cast("SelectSources", "denied", "reject", types=1), (0, {}))
        self.assertEqual(cast("Start", "denied", "never"), (2, {}))
        self.assertNotIn("start never", events())
        self.close("denied")

    def test_cancel_dialog(self):
        self.create("cancel")
        cast("SelectSources", "cancel", "selcancel", types=1)
        self.assertEqual(cast("Start", "cancel", "decline"), (1, {}))
        self.close("cancel")

    def test_session_closed_signal(self):
        self.create("ended")
        cast("SelectSources", "ended", "selended", types=1)
        closed = []
        sub = conn.signal_subscribe(BACKEND, SESSION, "Closed", session("ended"),
                                    None, Gio.DBusSignalFlags.NONE, lambda *_: closed.append(True))
        self.addCleanup(conn.signal_unsubscribe, sub)
        cast("Start", "ended", "ended")
        wait_until(lambda: closed)

    def cancel_request(self, method, args, pending):
        result = []

        def finished(bus, answer):
            result.append(bus.call_finish(answer).unpack())

        conn.call(BACKEND, BASE, CAST, method, args, None, NONE, 5000, None, finished)
        wait_until(pending)
        call(BACKEND, args.unpack()[0], REQUEST, "Close")
        wait_until(lambda: result)
        self.assertEqual(result, [(1, {})])

    def test_request_close(self):
        key = "waiting"
        self.create(key)
        cast("SelectSources", key, "selwait", types=1)
        args = V("(oossa{sv})", (request("hold"), session(key), APP, "", {}))
        self.cancel_request("Start", args, lambda: "start hold" in events())
        self.close(key)
        self.assertIn("close Request hold", events())

    def test_cancel_during_create_delay(self):
        key = "grace"
        args = V("(oosa{sv})", (request("creategrace"), session(key), APP, {}))

        def registered():
            try:
                return call(BACKEND, session(key), "org.freedesktop.DBus.Properties",
                            "Get", V("(ss)", (SESSION, "version"))) == (1,)
            except GLib.Error:
                return False

        self.cancel_request("CreateSession", args, registered)
        self.create(key)  # Both the request and session paths must be reusable.
        self.assertIn("close Session " + key, events())
        self.close(key)

    def test_frontend_disappears(self):
        self.create("orphan")
        daemon("ReleaseName", "(s)", FRONT)
        wait_until(lambda: "close Session orphan" in events())
        claim(FRONT)
        # Let the proxy see the new owner before the next test.
        wait_until(lambda: prop(BACKEND, "local.WemeetNiri.Status", "Selected"))


class FrontendTest(unittest.TestCase):
    def test_real_frontend_with_synthetic_stream(self):
        self.assertEqual(prop(FRONT, PUBLIC, "AvailableSourceTypes"), 7)
        self.assertTrue(prop(BACKEND, "local.WemeetNiri.Status", "Selected"))
        answers = {}

        def response(bus, sender, path, iface, name, args):
            answers[path] = args.unpack()

        sub = conn.signal_subscribe(FRONT, "org.freedesktop.portal.Request", "Response",
                                    None, None, Gio.DBusSignalFlags.NONE, response)
        self.addCleanup(conn.signal_unsubscribe, sub)

        def submit(method, args):
            path = call(FRONT, BASE, PUBLIC, method, args)[0]
            wait_until(lambda: path in answers)
            code, data = answers.pop(path)
            self.assertEqual(code, 0)
            return data

        opts = {"session_handle_token": V("s", "publictest"), "handle_token": V("s", "make")}
        handle = submit("CreateSession", V("(a{sv})", (opts,)))["session_handle"]
        opts = {"types": V("u", 1), "handle_token": V("s", "choose")}
        submit("SelectSources", V("(oa{sv})", (handle, opts)))
        opts = {"handle_token": V("s", "start")}
        result = submit("Start", V("(osa{sv})", (handle, "", opts)))
        self.assertEqual(result["streams"][0][1]["size"], (1024, 768))
        call(FRONT, handle, "org.freedesktop.portal.Session", "Close")
        wait_until(lambda: "close Session publictest" in events())


def exercise(mode):
    if mode == "frontend":
        with child("/usr/libexec/xdg-desktop-portal"):
            wait_until(lambda: daemon("NameHasOwner", "(s)", FRONT))
            return run(FrontendTest)

    claim(FRONT)
    # Reading this property activates the service through its shipped D-Bus file.
    if prop(BACKEND, CAST, "AvailableSourceTypes") != 7:
        raise RuntimeError("Unexpected GNOME ScreenCast capabilities")
    return run(BackendTests)


def run(suite):
    tests = unittest.defaultTestLoader.loadTestsFromTestCase(suite)
    return unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(tests).wasSuccessful()


if __name__ == "__main__":
    if sys.argv[1] == "mock":
        mock_gnome()
    else:
        with child(sys.executable, "-IB", __file__, "mock"):
            wait_until(lambda: daemon("NameHasOwner", "(s)", GNOME))
            ok = exercise(sys.argv[1])
        sys.exit(0 if ok else 1)
