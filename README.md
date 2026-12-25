# wemeet-window-share

[English](README.en.md) · [MIT](LICENSE)

让 **Niri 上的 Flatpak 版腾讯会议** 在系统共享选择框里同时显示「显示器」和「窗口」。可以直接选一扇窗口，也可以选 `niri Dynamic Cast Target`，在共享期间切换目标。

这是独立的社区兼容工具，只对应用 ID 为 `com.tencent.wemeet` 的客户端调整共享请求。保留腾讯会议自带的 XWayland 启动方式，无需修改客户端或安装额外的 PipeWire 库。

> [!IMPORTANT]
> 安装会调整当前用户在 Niri 下的 ScreenCast 后端，并重启用户级桌面 Portal。其他应用的屏幕共享请求也经过这个服务，按原参数转发到 GNOME。服务异常可能影响它们的共享。请在没有会议、录屏或投屏时安装或卸载。

## 适用环境

已在以下组合验证了窗口选择。其他版本的 Portal 可能采用不同的配置查找方式。

| 组件 | 已验证的版本或条件 |
| --- | --- |
| 桌面 | Fedora 45，Niri 26.04 开发构建，systemd 用户会话 |
| 客户端 | Flathub 的 [腾讯会议](https://flathub.org/apps/com.tencent.wemeet) 3.26.10.401，x86-64 |
| 屏幕共享 | xdg-desktop-portal 1.22.2，xdg-desktop-portal-gnome 51.0，PipeWire |
| 脚本 | 系统 Python 3、PyGObject，含 Gio、GLib 和 GLibUnix |

先确认 Niri 的 GNOME Portal 已经能为其他应用提供窗口选择。脚本需要 `niri`、`flatpak`、`systemctl`、`busctl` 和系统提供的 ScreenCast、Session、Request 后端 XML 文件。支持范围限于上表的组合，尚未验证原生 deb、RPM 或其他桌面后端。

## 安装

下载源代码并进入项目目录。运行时只需 [wemeet-niri.py](wemeet-niri.py) 这一个文件。所有命令都使用当前桌面用户执行，无需 sudo。

1. 完全退出腾讯会议，先检查环境。省略参数等同于 `status`。

   ```sh
   /usr/bin/python3 -I ./wemeet-niri.py status
   ```

2. 若提示环境满足安装前提，停止所有共享后安装，再确认状态。

   ```sh
   /usr/bin/python3 -I ./wemeet-niri.py install
   /usr/bin/python3 -I ./wemeet-niri.py status
   ```

3. 确认出现「当前路由 已使用兼容工具」。从原图标重新打开腾讯会议，在空会议里点击「共享屏幕」。在系统弹窗的「窗口」页选一扇没有私人内容的窗口，确认画面会更新。

安装后可移走下载目录。若检测到已有安装、冲突的 Portal 配置或正在共享，安装会停止。若只找到部分安装文件，`status` 会列出已有和缺少的文件，方便核对。

## 使用动态目标

在「窗口」页选择 `niri Dynamic Cast Target` 并确认，再聚焦要展示的窗口，触发 `set-dynamic-cast-window`。动态目标由 [Niri](https://niri-wm.github.io/niri/Screencasting.html) 提供。切换目标会改变其他参会者看到的内容。

如已有对应快捷键，沿用你的配置即可。安装提示中的 `Mod+F8` 是示例，脚本不会写入 Niri 配置。如需自行绑定，可将下方三条动作合入已有的 `binds` 块，先检查按键冲突。

```kdl
binds {
    Mod+F8  { set-dynamic-cast-window; }
    Mod+F9  { set-dynamic-cast-monitor; }
    Mod+F10 { clear-dynamic-cast-target; }
}
```

- `Mod+F8` 展示当前窗口。
- `Mod+F9` 会展示**整个当前显示器**，包括通知和其他窗口。
- `Mod+F10` 清空目标。要结束共享，请使用腾讯会议的「结束共享」。

## 卸载和升级

退出腾讯会议，停止共享、录屏和投屏后，用**已安装的副本**卸载。下面的命令也适用于下载目录已经删除的情况。

```sh
/usr/bin/python3 -I "${XDG_DATA_HOME:-$HOME/.local/share}/wemeet-niri/wemeet-niri.py" uninstall
```

更新源码不会自动更新已安装的副本。升级前请先比对并备份本地改动，再用已安装的副本卸载，最后从更新后的源码目录执行检查和安装。

安装时，工具会在 `wemeetniri.portal` 中记录脚本的 SHA-256 校验值。卸载时发现文件被修改，工具会在删除任何文件前停止。若该文件丢失，请用当初安装时的原始源码脚本卸载。未记录校验值的旧副本无法自行检测脚本改动。

<details>
<summary>安装会写入哪些文件？</summary>

下表使用默认的 XDG 目录。若设置了 `XDG_DATA_HOME` 或 `XDG_CONFIG_HOME`，路径会随之改变。

| 文件 | 用途 |
| --- | --- |
| `~/.local/share/wemeet-niri/wemeet-niri.py` | 独立运行的脚本副本 |
| `~/.local/share/xdg-desktop-portal/portals/wemeetniri.portal` | 声明 ScreenCast 接口 |
| `~/.local/share/xdg-desktop-portal/niri-portals.conf` | Niri 的 ScreenCast 后端优先级 |
| `~/.local/share/dbus-1/services/org.freedesktop.impl.portal.desktop.wemeetniri.service` | 用户会话 D-Bus 激活 |
| `~/.config/systemd/user/wemeet-niri-portal.service` | systemd 用户服务 |

安装使用独占创建。已有文件不会被覆盖，安装失败时会尝试撤销本次新增的文件。原有的系统配置和腾讯会议文件保持不变。

</details>

## 实现与隐私

1. 桌面 Portal 通过 [ScreenCast 后端接口](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.impl.portal.ScreenCast.html) 调用本服务。服务检查调用方是否为当前桌面 Portal，并按会话记录应用 ID。
2. 对腾讯会议，若 `types` 为显示器（`1`）或缺省，转发时加入窗口（`2`），得到 `3`。原有的光标模式、多选设置等保持不变。
3. 为兼容客户端的异步时序，成功创建会话后延迟 200 毫秒回复，先暂存 `SelectSources`，收到 `Start` 后按顺序提交给 GNOME。GNOME 选择来源失败时不会继续启动共享。
4. GNOME 负责实际选择与授权。服务转发控制消息和流描述，处理取消与会话结束。它不打开 PipeWire 视频流，不读取或保存画面、音频。

## 常见问题

| 现象 | 建议 |
| --- | --- |
| 只有显示器或没有弹窗 | 确认客户端为 `com.tencent.wemeet`，完全退出后重开。检查 `status` 的当前路由和 `systemctl --user status wemeet-niri-portal.service`。 |
| 已有 `default` 或 ScreenCast 配置 | 先查看 [Portal 配置优先级](https://flatpak.github.io/xdg-desktop-portal/docs/portals.conf.html)。请保留已有配置，不要为了安装而直接删除它。 |
| 有窗口页，没有动态目标 | 检查 Niri 版本和 GNOME ScreenCast 后端。普通窗口共享可单独使用。 |
| 调整窗口大小或切换动态目标时腾讯会议闪退 | 可搭配 [YoungJurry/wemeet-screenshare-fix](https://github.com/YoungJurry/wemeet-screenshare-fix) 的 [PipeWire Guard](https://github.com/YoungJurry/wemeet-screenshare-fix/blob/1d9c703e50fbdd4229f008b140a8e4888c149f8c/src/guard.c) 使用。在 Niri 上用独立启动器为 Flatpak 版 `3.26.10.401` 加载 Guard 后，空会议测试中未再闪退。本项目不含 Guard 和该启动器。 |
| 其他应用共享异常 | 停止共享后按上面的卸载步骤恢复原路由。 |

本项目与腾讯、Niri 和 GNOME 官方无隶属关系。源码按 [MIT 许可证](LICENSE) 发布，不包含腾讯会议客户端、图标或第三方补丁。
