#!/usr/bin/python3 -I
"""腾讯会议（Flatpak）与 Niri 的 GNOME ScreenCast 兼容工具，适用于 Fedora 45。
默认只检查。install 启用，uninstall 撤销。不要用 sudo。
保留 GNOME 选择和授权流程。仅处理 XDG 后端的控制消息，不读取画面。
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from gi.repository import Gio, GLib, GLibUnix

APP = "com.tencent.wemeet"
CREATE_GRACE_MS = 200
OK = GLib.Variant("(ua{sv})", (0, {}))
BASE = "/org/freedesktop/portal/desktop"
FRONT = "org.freedesktop.portal.Desktop"
IMPL = "org.freedesktop.impl.portal."
CAST, SESSION, REQUEST = (IMPL + s for s in ("ScreenCast", "Session", "Request"))
GNOME = IMPL + "desktop.gnome"
BUS = IMPL + "desktop.wemeetniri"
INFO = "local.WemeetNiri.Status"
UNIT = "wemeet-niri-portal.service"
XDP_UNIT = "xdg-desktop-portal.service"
CONFIG = Path(os.getenv("XDG_CONFIG_HOME") or Path.home()/".config")
DATA = Path(os.getenv("XDG_DATA_HOME") or Path.home()/".local/share")
COPY = DATA / "wemeet-niri" / "wemeet-niri.py"
PORTAL = DATA / "xdg-desktop-portal/portals/wemeetniri.portal"
ROUTE = DATA / "xdg-desktop-portal/niri-portals.conf"
V = GLib.Variant
U = GLib.VariantType.new("u")
NONE = Gio.DBusCallFlags.NONE


def window_option(params):
    """Preserve variant signatures, including nested values in other options."""
    if params.get_child_value(2).get_string() != APP:
        return params
    options = GLib.VariantDict.new(params.get_child_value(3))
    types = options.lookup_value("types", None)
    if types is not None and (not types.is_of_type(U) or types.get_uint32() != 1):
        return params
    # The XDG default when absent is MONITOR (1). Offer WINDOW (2) as well.
    options.insert_value("types", V("u", 3))
    return V.new_tuple(*(params.get_child_value(i) for i in range(3)), options.end())


def interface(name):
    path = Path("/usr/share/dbus-1/interfaces") / (name + ".xml")
    return Gio.DBusNodeInfo.new_for_xml(path.read_text()).lookup_interface(name)


class Backend:
    """An opt-in ScreenCast backend. PipeWire remains between the portal and the app."""

    def __init__(self, conn):
        self.conn = conn
        self.sessions = {}
        self.selections = {}
        self.requests = {}
        self.reader = None
        self.schema = {i: interface(i) for i in (CAST, REQUEST, SESSION)}
        flags = Gio.DBusProxyFlags
        self.front = Gio.DBusProxy.new_sync(
            conn, flags.DO_NOT_AUTO_START | flags.DO_NOT_LOAD_PROPERTIES |
            flags.DO_NOT_CONNECT_SIGNALS, None, FRONT, BASE,
            "org.freedesktop.portal.ScreenCast", None)
        self.gnome = Gio.DBusProxy.new_sync(
            conn, flags.NONE, None, GNOME, BASE, CAST, None)
        self.front.connect("notify::g-name-owner", self.front_changed)
        self.gnome.connect("notify::g-name-owner", self.gnome_changed)
        self.gnome.connect("g-properties-changed", self.properties_changed)
        conn.signal_subscribe(GNOME, SESSION, "Closed", None, None,
                              Gio.DBusSignalFlags.NONE, self.closed)
        conn.register_object(BASE, self.schema[CAST], self.dispatch, self.prop, None)
        self.info = Gio.DBusNodeInfo.new_for_xml(
            f'<node><interface name="{INFO}"><property name="Selected" type="b" '
            'access="read"/></interface></node>')
        conn.register_object(BASE, self.info.interfaces[0], None, self.prop, None)

    def prop(self, conn, sender, path, iface, key):
        owner = self.front.get_name_owner()
        if iface == INFO:
            return V("b", bool(owner and self.reader == owner))
        if iface == SESSION:
            return V("u", 1)
        if not owner or sender == owner:
            self.reader = sender
        return self.gnome.get_cached_property(key) or V("u", 0)

    def properties_changed(self, proxy, changed, invalidated):
        if self.conn.is_closed():
            return
        payload = V.new_tuple(V("s", CAST), changed, V("as", list(invalidated or [])))
        self.conn.emit_signal(None, BASE, "org.freedesktop.DBus.Properties",
                              "PropertiesChanged", payload)

    def drop(self, table, path):
        if table is self.sessions:
            self.selections.pop(path, None)
        entry = table.pop(path, None)
        if entry:
            self.conn.unregister_object(entry[0])
        return entry

    def closed(self, conn, sender, path, iface, member, params):
        entry = self.drop(self.sessions, path)
        if entry and entry[1] == self.front.get_name_owner() and not conn.is_closed():
            conn.emit_signal(entry[1], path, SESSION, "Closed", V("()", ()))

    def gnome_changed(self, *_):
        for path in list(self.sessions):
            self.closed(self.conn, None, path, None, None, None)
        for entry in list(self.requests.values()):
            entry[2].cancel()

    def close_remote(self, path, iface):
        if not self.conn.is_closed():
            self.conn.call(GNOME, path, iface, "Close", None, None,
                           Gio.DBusCallFlags.NO_AUTO_START, 2500, None, None)

    def finish(self):
        for table, iface in ((self.requests, REQUEST), (self.sessions, SESSION)):
            for path in list(table):
                entry = self.drop(table, path)
                if iface == REQUEST:
                    entry[2].cancel()
                self.close_remote(path, iface)

    def front_changed(self, *_):
        if self.sessions or self.requests:
            self.finish()

    def dispatch(self, conn, sender, path, iface, member, args, invocation):
        if sender != self.front.get_name_owner():
            invocation.return_dbus_error("org.freedesktop.DBus.Error.AccessDenied",
                                         "Only the desktop portal can call this backend")
            return
        try:
            if iface in (SESSION, REQUEST):
                table = self.sessions if iface == SESSION else self.requests
                entry = self.drop(table, path)
                if not entry or entry[1] != sender:
                    invocation.return_value(V("()", ()))
                    return
                if iface == REQUEST:
                    entry[2].cancel()

                def close_done(c, result):
                    try:
                        c.call_finish(result)
                    except GLib.Error as err:
                        # A dialog can disappear on its own as Close is sent.
                        if not (Gio.DBusError.get_remote_error(err) or "").endswith(
                                ("UnknownObject", "UnknownMethod")):
                            invocation.return_gerror(err)
                            return
                    invocation.return_value(V("()", ()))

                conn.call(GNOME, path, iface, "Close", args, None, NONE,
                          5000, None, close_done)
                return
            self.cast(sender, member, args, invocation)
        except Exception as exc:
            print("ScreenCast 处理失败", type(exc).__name__, file=sys.stderr, flush=True)
            invocation.return_dbus_error("org.freedesktop.DBus.Error.Failed",
                                         "ScreenCast backend failed")

    def cast(self, sender, member, args, invocation):
        # 3.26.10.401 can issue Start as soon as the SelectSources call
        # returns, without waiting for the asynchronous Response. Commit the
        # configuration locally, then apply it in order when Start arrives.
        # Only the desktop portal can call this method. No user consent or
        # streams are returned by SelectSources; GNOME still handles Start.
        if member == "SelectSources":
            key = args.get_child_value(1).get_string()
            entry = self.sessions.get(key)
            if (entry and entry[1:] == (sender, APP)
                    and args.get_child_value(2).get_string() == APP):
                self.selections[key] = args
                invocation.return_value(OK)
                return
        req, sess, app = (args.get_child_value(i).get_string() for i in range(3))
        if not req.startswith(BASE + "/request/") or not sess.startswith(BASE + "/session/"):
            invocation.return_value(V("(ua{sv})", (2, {})))
            return
        if req in self.requests or (member == "CreateSession" and sess in self.sessions):
            invocation.return_value(V("(ua{sv})", (2, {})))
            return
        current = self.sessions.get(sess)
        targeted = current and current[1:] == (sender, APP) and app == APP
        selection = self.selections.pop(sess, None) if targeted and member == "Start" else None
        cancel = Gio.Cancellable()
        reg = self.conn.register_object(req, self.schema[REQUEST], self.dispatch, None, None)
        self.requests[req] = (reg, sender, cancel)

        def forget():
            if self.requests.get(req, (None,))[0] == reg:
                self.drop(self.requests, req)

        def complete(conn, result, selecting=False):
            try:
                response = conn.call_finish(result)
                if sender != self.front.get_name_owner():
                    forget()
                    return
                success = response.get_child_value(0).get_uint32() == 0
                if selecting and success:
                    if cancel.is_cancelled() or self.sessions.get(sess) != current:
                        forget()
                        invocation.return_value(V("(ua{sv})", (1, {})))
                        return
                    forward()
                    return
                if member == "CreateSession" and success:
                    ident = conn.register_object(sess, self.schema[SESSION],
                                                 self.dispatch, self.prop, None)
                    session = (ident, sender, app)
                    self.sessions[sess] = session
                    if app == APP:
                        # GNOME has finished the request, so cancelling it now
                        # must also close the session it already created.
                        def discard_session():
                            if self.sessions.get(sess) is session:
                                self.drop(self.sessions, sess)
                                self.close_remote(sess, SESSION)

                        handler = cancel.connect(discard_session)
                        # Give the client time to subscribe to the portal's
                        # Response signal. Only delay this app, never the bus.
                        def created():
                            cancel.disconnect(handler)
                            forget()
                            if self.sessions.get(sess) is not session:
                                invocation.return_value(V("(ua{sv})", (1, {})))
                            else:
                                invocation.return_value(response)
                            return GLib.SOURCE_REMOVE
                        GLib.timeout_add(CREATE_GRACE_MS, created)
                        return
                forget()
                invocation.return_value(response)
            except GLib.Error as err:
                forget()
                if cancel.is_cancelled():
                    invocation.return_value(V("(ua{sv})", (1, {})))
                else:
                    invocation.return_gerror(err)

        reply_type = GLib.VariantType.new("(ua{sv})")
        def forward():
            # Start includes the interactive GNOME dialog. Do not time it out.
            timeout = 2147483647 if member == "Start" else 30000
            self.conn.call(GNOME, BASE, CAST, member, args, reply_type,
                           NONE, timeout, cancel, complete)
        if selection is not None:
            self.conn.call(GNOME, BASE, CAST, "SelectSources", window_option(selection),
                           reply_type, NONE, 30000, cancel, complete, True)
        else:
            forward()


def serve():
    conn = Gio.bus_get_sync(Gio.BusType.SESSION)
    conn.set_exit_on_close(False)
    backend = Backend(conn)
    loop = GLib.MainLoop()
    def stop(*_):
        loop.quit()
        return GLib.SOURCE_REMOVE
    conn.connect("closed", stop)
    for sig in (signal.SIGTERM, signal.SIGINT):
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, sig, stop)
    owner_id = Gio.bus_own_name_on_connection(conn, BUS, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                                              None, stop)
    try:
        loop.run()
    finally:
        backend.finish()
        if not conn.is_closed():
            conn.flush_sync(None)
            Gio.bus_unown_name(owner_id)


def files():
    # XDP 1.22 reads these in addition to, and below, the user's config
    # directory. Nothing is added to the existing portals.conf.
    if any(c in str(COPY) for c in ('"', "\\", "%", "$", "\n", "\r")):
        raise ValueError("当前数据目录路径不适合直接写入服务文件。")
    exec_line = f'/usr/bin/python3 -I "{COPY}" serve'
    script = Path(__file__).read_bytes()
    return {
        COPY: script,
        # Keep the original checksum outside COPY so it can verify itself on uninstall.
        PORTAL: (f"[portal]\nDBusName={BUS}\nInterfaces={CAST};\n"
                 f"# wemeet-niri.py SHA256={sha256(script).hexdigest()}\n").encode(),
        CONFIG / "systemd/user" / UNIT: (
            "[Unit]\nDescription=WeMeet window choice for Niri\n"
            "PartOf=graphical-session.target\n\n[Service]\nType=dbus\n"
            f"BusName={BUS}\nExecStart={exec_line}\n").encode(),
        DATA / "dbus-1/services" / (BUS + ".service"): (
            f"[D-BUS Service]\nName={BUS}\nExec={exec_line}\nSystemdService={UNIT}\n").encode(),
        ROUTE: (f"# Managed by wemeet-niri.py\n[preferred]\n{CAST}=wemeetniri;gnome;\n").encode(),
    }


def existing_files(wanted):
    found = [path for path in wanted if os.path.lexists(path)]
    for path in found:
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"{path} 是符号链接或非普通文件，已停止。")
    return found


def run(*cmd, check=True):
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=35)
    if check and p.returncode:
        raise RuntimeError(f"{' '.join(cmd)} 失败。{p.stderr.strip()}")
    return p.stdout.strip()


def systemctl(*args, check=True):
    return run("systemctl", "--user", *args, check=check)


def get_prop(dest, iface, prop):
    return run("busctl", "--user", "--timeout=7s", "get-property", dest, BASE, iface, prop)


def ready():
    return get_prop(BUS, INFO, "Selected") == "b true"


def live_casts():
    return json.loads(run("niri", "msg", "--json", "casts"))


def preflight():
    if os.getuid() == 0:
        raise RuntimeError("请用当前桌面用户运行，不要加 sudo。")
    if "niri" not in os.getenv("XDG_CURRENT_DESKTOP", "").lower().split(":"):
        raise RuntimeError("请先登录 Niri 会话。")
    run("flatpak", "info", "--show-ref", APP)
    for iface in (CAST, SESSION, REQUEST):
        interface(iface)
    if not int(get_prop(GNOME, CAST, "AvailableSourceTypes").split()[-1]) & 2:
        raise RuntimeError("当前 GNOME Portal 未提供窗口共享。")
    if os.getenv("XDG_DESKTOP_PORTAL_DIR"):
        raise RuntimeError("已有自定义 Portal 目录，不能自动配置。")
    for root in [str(CONFIG)] + (os.getenv("XDG_CONFIG_DIRS") or "/etc/xdg").split(":"):
        for leaf in ("niri-portals.conf", "portals.conf"):
            conf = Path(root)/"xdg-desktop-portal"/leaf
            if not conf.exists():
                continue
            keys = {l.split("=", 1)[0].strip() for l in conf.read_text().splitlines() if "=" in l}
            if keys & {CAST, "default"}:
                raise RuntimeError(f"{conf} 已设置共享后端或默认后端，未覆盖。")
            break
    if (DATA/"xdg-desktop-portal/portals.conf").exists():
        raise RuntimeError("数据目录已有通用 portals.conf，已停止以免影响其他接口。")


def check_idle(streams):
    if streams:
        raise RuntimeError("请先停止正在进行的共享、投屏或录屏，再重试。")


def status():
    wanted = files()
    found = existing_files(wanted)
    if found and len(found) != len(wanted):
        details = "\n".join(f"{'已有' if p in found else '缺少'} {p}" for p in wanted)
        raise RuntimeError(f"安装不完整或已有配置冲突，请先核对文件。\n{details}")
    print("兼容工具", "已安装" if found else "未安装")
    if found:
        if COPY.read_bytes() != wanted[COPY]:
            print("已安装的脚本与当前脚本不同，请在升级前核对本地改动。")
        print("当前路由", "已使用兼容工具" if ready() else "未选用兼容工具")
    else:
        preflight()
    streams = live_casts()
    print("当前动态共享流数量", sum(bool(s.get("is_dynamic_target")) for s in streams))
    if not found:
        check_idle(streams)
        print("当前环境满足安装前提。未修改设置。")


def reload_services():
    systemctl("daemon-reload")
    # The session bus usually notices new service files by itself.
    run("busctl", "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus",
        "org.freedesktop.DBus", "ReloadConfig", check=False)


def restore(created):
    # Remove our route first. Keep the backend available until XDP restarts.
    if ROUTE in created:
        ROUTE.unlink(missing_ok=True)
    try:
        if ROUTE in created:
            systemctl("restart", XDP_UNIT)
    finally:
        try:
            if CONFIG / "systemd/user" / UNIT in created:
                systemctl("stop", UNIT, check=False)
        finally:
            for p in reversed(created):
                if p != ROUTE:
                    p.unlink(missing_ok=True)
            reload_services()


def install():
    wanted = files()
    found = existing_files(wanted)
    if found:
        raise RuntimeError(f"已有文件 {found[0]}，为避免覆盖请先检查 status。")
    preflight()
    check_idle(live_casts())
    created = []
    try:
        for path, content in wanted.items():
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("xb") as file:
                created.append(path)
                file.write(content)
        reload_services()
        systemctl("start", UNIT)
        systemctl("restart", XDP_UNIT)
        frontend = "org.freedesktop.portal.ScreenCast"
        if not int(get_prop(FRONT, frontend, "AvailableSourceTypes").split()[-1]) & 2:
            raise RuntimeError("重启后前端不支持窗口类型。")
        if not ready():
            raise RuntimeError("桌面 Portal 没有选中兼容工具。")
    except BaseException:
        print("安装未完成，正在撤销本次新增的文件。", file=sys.stderr)
        if created:
            restore(created)
        raise
    print("已启用。重新打开腾讯会议，在系统共享选择框的窗口页选择 niri Dynamic Cast Target。")
    print("切到要展示的窗口，再按 Mod+F8。请先在空会议测试。")
    print("撤销命令", f'/usr/bin/python3 -I "{COPY}" uninstall')


def uninstall():
    if os.getuid() == 0:
        raise RuntimeError("请用当前桌面用户运行，不要加 sudo。")
    expected = files()
    found = existing_files(expected)
    if not found:
        print("没有检测到已安装的工具。")
        return
    if COPY in found and PORTAL not in found and Path(__file__).samefile(COPY):
        raise RuntimeError(f"缺少 {PORTAL}，无法校验已安装的脚本，请使用原始安装脚本卸载。")
    for path in found:
        if path.read_bytes() != expected[path]:
            changed = f"{COPY} 或 {PORTAL}" if path == PORTAL else str(path)
            raise RuntimeError(f"{changed} 与安装时的内容不同，已停止，未删除任何文件。")
    check_idle(live_casts())
    restore(found)
    print("已移除兼容工具，恢复原来的共享选择方式。")


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", nargs="?", default="status",
                   choices=["status", "install", "uninstall", "serve"],
                   help="status 只检查，install 安装并重启用户 Portal，uninstall 撤销并重启，serve 由系统调用。")
    action = p.parse_args().action
    try:
        {"serve": serve, "status": status, "install": install, "uninstall": uninstall}[action]()
    except (GLib.Error, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print("操作未完成。", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
