# wemeet-window-share

[简体中文](README.md) · [MIT](LICENSE)

Share a **single window** from the Tencent Meeting (WeMeet) Flatpak on Niri. The system picker offers both monitors and windows. Choose `niri Dynamic Cast Target` to switch the shared content during a meeting.

This independent community tool adjusts requests only for the exact application ID `com.tencent.wemeet`. It works with the client's usual XWayland launcher, leaves the client files intact and requires no extra PipeWire library.

> [!IMPORTANT]
> Installation changes the ScreenCast backend for your Niri user session and restarts the desktop portal. Screen sharing requests from other apps also pass through this service, which forwards their original arguments to GNOME. A service failure can affect those apps. Finish meetings, recordings and casts before installing or removing it.

## Tested setup

| Component | Tested configuration |
| --- | --- |
| Desktop | Fedora 45, a Niri 26.04 development build, systemd user session |
| Client | [WeMeet on Flathub](https://flathub.org/apps/com.tencent.wemeet) 3.26.10.401, x86-64 |
| Screen sharing | xdg-desktop-portal 1.22.2, xdg-desktop-portal-gnome 51.0, PipeWire |
| Script | System Python 3 and PyGObject with Gio, GLib and GLibUnix |

First check that the GNOME portal already offers windows to other apps on Niri. The script expects `niri`, `flatpak`, `systemctl`, `busctl` and the system's ScreenCast, Session and Request backend XML files. Other portal versions may discover configuration differently. Native deb and RPM packages and other desktop backends are untested.

## Install

Enter the source directory. The only runtime file from this project is [wemeet-niri.py](wemeet-niri.py). Run it as your desktop user without sudo. The script prints its messages in Chinese.

1. Quit WeMeet completely. Check the environment. Running without a command also checks status.

   ```sh
   /usr/bin/python3 -I ./wemeet-niri.py status
   ```

2. If the check reports `当前环境满足安装前提`, stop all sharing, then install and check again.

   ```sh
   /usr/bin/python3 -I ./wemeet-niri.py install
   /usr/bin/python3 -I ./wemeet-niri.py status
   ```

3. Look for `当前路由 已使用兼容工具` to confirm that the portal selected the backend. Launch WeMeet normally. In an empty meeting, click **Share Screen**, choose the window tab in the system picker and select a harmless test window. Check that its content updates.

Installation creates a standalone copy. You can remove the download directory afterwards. The installer stops on an existing installation, conflicting portal preferences or an active cast. For a partial installation, `status` lists the files it found and the ones that are missing.

## Switch targets

Choose `niri Dynamic Cast Target` on the window tab and confirm. Focus a window and trigger `set-dynamic-cast-window`. [Niri provides the dynamic target](https://niri-wm.github.io/niri/Screencasting.html). Changes to this target affect what participants can see.

Use your existing bindings if available. The installer suggests `Mod+F8` as an example and leaves your Niri configuration alone. To use the example below, check for conflicts and merge the actions into your existing `binds` block.

```kdl
binds {
    Mod+F8  { set-dynamic-cast-window; }
    Mod+F9  { set-dynamic-cast-monitor; }
    Mod+F10 { clear-dynamic-cast-target; }
}
```

- `Mod+F8` shares the focused window.
- `Mod+F9` shares the **entire focused monitor**, including notifications and other windows.
- `Mod+F10` clears the target. End the session with **Stop Sharing** in WeMeet.

## Uninstall or upgrade

Quit WeMeet and stop all sharing and recording. Use the **installed copy** even if the download directory has been removed.

```sh
/usr/bin/python3 -I "${XDG_DATA_HOME:-$HOME/.local/share}/wemeet-niri/wemeet-niri.py" uninstall
```

Updating the source leaves the installed copy unchanged. To upgrade, review and back up local changes, uninstall with the installed copy, then run the checks and install from the updated source directory.

The installer records the script's SHA-256 checksum in `wemeetniri.portal`. If any file has changed, removal stops before deleting anything. If the portal file is missing, uninstall with the original source script used for installation. Older copies installed without a checksum cannot detect edits to their own script.

<details>
<summary>Which files are installed?</summary>

The following defaults follow `XDG_DATA_HOME` and `XDG_CONFIG_HOME` when set.

| File | Purpose |
| --- | --- |
| `~/.local/share/wemeet-niri/wemeet-niri.py` | Standalone copy of the script |
| `~/.local/share/xdg-desktop-portal/portals/wemeetniri.portal` | ScreenCast backend definition |
| `~/.local/share/xdg-desktop-portal/niri-portals.conf` | Niri ScreenCast backend preference |
| `~/.local/share/dbus-1/services/org.freedesktop.impl.portal.desktop.wemeetniri.service` | Session D-Bus activation |
| `~/.config/systemd/user/wemeet-niri-portal.service` | systemd user service |

The installer uses exclusive file creation, preserves existing files and attempts to roll back new files if activation fails.

</details>

## How it works

1. The desktop portal calls the [ScreenCast backend interface](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.impl.portal.ScreenCast.html). The service checks the caller against the current desktop portal owner and tracks the app ID for each session.
2. For WeMeet, a monitor-only (`1`) or omitted `types` option becomes monitor plus window (`3`). Other options, including cursor mode and multiple selection, keep their original types and values.
3. To accommodate the client's asynchronous request timing, the service delays a successful session creation response by 200 ms. It stores the selection options until `Start`, then calls the GNOME backend in order. A failed selection prevents the start.
4. GNOME handles the actual choice and consent. The service relays control messages and stream descriptors, handles cancellation and closes sessions. It never opens the PipeWire video stream or records video or audio.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Only monitors, or no dialog | Confirm the Flatpak app ID, quit fully and relaunch. Check `status` and `systemctl --user status wemeet-niri-portal.service`. |
| Existing `default` or ScreenCast preference | Review [portal configuration precedence](https://flatpak.github.io/xdg-desktop-portal/docs/portals.conf.html). Preserve your existing configuration. |
| Windows appear but the dynamic target is missing | Check the Niri version and GNOME ScreenCast backend. Individual windows can be shared independently. |
| WeMeet crashes when resizing a window or switching targets | Try [PipeWire Guard](https://github.com/YoungJurry/wemeet-screenshare-fix/blob/1d9c703e50fbdd4229f008b140a8e4888c149f8c/src/guard.c) from [YoungJurry/wemeet-screenshare-fix](https://github.com/YoungJurry/wemeet-screenshare-fix). On Niri, we used a separate launcher to load Guard into the WeMeet Flatpak `3.26.10.401`. The crash did not recur in our test meeting. Guard and the launcher are separate from this project. |
| Another app cannot share | Stop active casts and follow the uninstall steps to restore previous routing. |

An independent community project unaffiliated with Tencent, Niri or GNOME. Distributed under the [MIT License](LICENSE). No Tencent client files, icons or third-party patches are included.
