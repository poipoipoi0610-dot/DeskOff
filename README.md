# DeskOff · 下班关屏

离开工位时，把桌面切到虚拟显示器，让桌上的实体屏熄灭。远程连接仍可使用主屏和扩展屏。回到工位，再次打开 DeskOff 即可接回原来的显示器。

项目收录原版 macOS「下班关屏」2.4，以及新移植的 Windows 和 Linux 1.0.0。

| 平台 | 远程输出 | 恢复入口 |
| --- | --- | --- |
| Windows 10 / 11，x64 或 ARM64 | 已安装的虚拟显示驱动，或 HDMI 显示模拟器 | 再次打开、执行 `restore`、在已解锁桌面按 Ctrl+Alt+F11 |
| Linux X11 | 同一 X 服务器上可配置模式的虚拟输出，或 HDMI 显示模拟器 | 再次打开、执行 `restore`、已解锁桌面按 F12 |
| Linux GNOME Wayland | Mutter 在当前桌面枚举到的远程输出，或 HDMI 显示模拟器 | 再次打开、执行 `restore`，也可在 GNOME 键盘设置里为它绑定快捷键 |
| macOS | 原版在启动时为每块实体屏创建虚拟屏 | 再次打开或按 F12。锁屏后可用实体键盘触发恢复 |

## 第一次使用

1. Windows 或 Linux 上，每块要关掉的实体屏需要一个独立的远程输出。比如双屏工位需要两个虚拟输出，或两个 HDMI 显示模拟器（俗称显卡欺骗器）。让它们在本机显示设置里可见，并提供与实体屏相同的分辨率。保持实体屏在线，选择扩展桌面，把一块实体屏设为主屏。虚拟输出可以待用。
2. 先从另一台设备连接这个工位的现有桌面，例如使用 NoMachine 的物理桌面共享。首次切换时可从远端确认画面和输入。Windows RDP 的独立会话、另一套 Xvfb 桌面及 XWayland 窗口与这个工位使用不同的显示配置。
3. 打开 DeskOff。它列出系统识别的屏幕、分辨率、坐标和主屏标记。按 **实体编号=远程编号** 输入一一对应的关系，例如 `1=3 2=4`。编号以本机列表为准，保存后按设备标识匹配。
4. 首次从启动入口完成配对后，会试关 **20 秒**并自动恢复。确认远端两块屏幕都可见、窗口能拖动、实体屏能恢复，再打开一次即可长期使用。远程软件如果记住了旧屏幕，需在其屏幕选择器中重新选择远程输出。

Windows 的软件虚拟屏可由现有的间接显示驱动提供。可参考 [Virtual Display Driver 项目](https://github.com/VirtualDrivers/Virtual-Display-Driver)。具体驱动由使用者选择并单独安装。Linux 需由当前显卡驱动或桌面提供远程输出。HDMI 模拟器也适合无法创建软件虚拟输出的机器。

## Windows

解压与 CPU 架构对应的完整 ZIP，双击文件夹里的 **DeskOff.exe**。随包附带 Python 运行时，程序可在普通用户的本机交互桌面运行。保留同目录的 `runtime` 文件夹和 `deskoff.pyz`。

也可在解压目录的 PowerShell 中运行以下命令。

```powershell
.\DeskOff.exe list
.\DeskOff.exe setup 1=3 2=4
.\DeskOff.exe trial
.\DeskOff.exe off
.\DeskOff.exe restore
```

## Linux

解压 Linux 压缩包后，在解压目录运行 `sh install.sh` 即可从应用菜单打开 DeskOff。也可直接运行 `./deskoff`。需要 Python 3.8 或更新版本。X11 需要 `xrandr`，GNOME Wayland 需要系统 Python 的 PyGObject。Debian / Ubuntu 对应的软件包为 `python3`、`x11-xserver-utils` 和 `python3-gi`。KDE Plasma 等桌面可使用 X11 会话。目前的 Wayland 后端对接 GNOME Mutter。

```sh
./deskoff list
./deskoff setup 1=3 2=4
./deskoff trial
./deskoff off
./deskoff restore
```

GNOME 用户可在「设置 → 键盘 → 自定义快捷键」中绑定恢复命令，例如 `/home/你的用户名/.local/bin/deskoff restore`。X11 的 F12 被其他应用占用时也可以使用桌面快捷键。系统电源管理可用时，DeskOff 会在远程会话期间请求保持唤醒。

## 会话与恢复

- `list` 查看输出，`setup` 保存配对，`trial` 限时试关，`off` 持续关屏，`restore` 恢复。`toggle` 或不带参数启动会按当前状态切换。`off` 和 `trial` 在会话期间保持运行。恢复命令可以从第二个终端或同一桌面的另一窗口执行。
- 切换前先向系统验证布局，再将当前的活动输出、分辨率、排列和主屏写入恢复文件。远程输出按相应实体屏的布局启用。远程刷新率取决于虚拟输出支持的模式，Windows 的 DPI 比例由系统针对每块显示器管理。
- 关闭运行窗口或主进程异常退出时，独立的恢复进程会尝试接回原屏。如果显示器被拔掉，请先重新接回，再运行 `restore`。程序核对系统报告的活动布局后才移除快照。
- Windows 和 Linux 的桌面快捷键受锁屏界面管控。若本机将锁屏，先确认远程工具能够连接并解锁原桌面，然后再用恢复键或命令。macOS 2.4 的锁屏实体键盘恢复使用了 macOS 专用接口。
- 屏幕切换与账户锁定是两项独立操作。DeskOff 沿用当前账户的锁屏策略。Windows 使用当前会话的临时显示配置，GNOME 使用临时 Mutter 配置。
- Windows 的配对与恢复文件位于 `%LOCALAPPDATA%\DeskOff`。Linux 默认保存在 `~/.local/state/deskoff`，也支持 `XDG_STATE_HOME`。

## macOS 原版

Apple 芯片 Mac 可解压原版 `DeskOff-2.4-macos-arm64.zip`，打开其中的「下班关屏」。安装了 Xcode 命令行工具后，也可从源码构建。构建结果为 `dist/DeskOff-macOS.zip`，解压到本机后可打开应用。原版依赖 macOS 的私有虚拟显示接口，接口可用性随系统版本变化。下面的 `--check` 只查询接口与活动屏幕。

```sh
sh macos/build.sh
check_dir=$(mktemp -d)
ditto -x -k dist/DeskOff-macOS.zip "$check_dir"
"$check_dir/下班关屏.app/Contents/MacOS/DisplaySleep" --check
```

## 从源码运行与打包

从仓库根目录运行。Windows 可使用 `py -3` 代替 `python3`。构建 Windows 包另外需要 Go 编译启动器，并会从 python.org 下载经 SHA-256 校验的 CPython 嵌入式运行时。产物默认放入 `dist/`。

```sh
python3 -m deskoff list
python3 -m unittest discover -s tests
python3 tools/package.py linux
python3 tools/package.py windows-x64 windows-arm64
```

本次在 Ubuntu 24.04 隔离桌面使用两种分辨率验证了 X11 和 GNOME Wayland 的切换与恢复。X11 下通过 VNC 读取了两个屏幕的画面并向副屏发送鼠标输入，也验证了 F12、限时试关和主进程异常退出后的恢复。Windows 包已核对 x64 / ARM64 架构与内置依赖，显示路径、布局和回滚通过模拟接口测试。真实 Windows 显卡与显示器的切换仍待实测。在有控制台显示器的 Windows 机器上运行上述测试，还会调用系统接口验证当前布局。

显示接口参见 [Windows CCD](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setdisplayconfig)、[GNOME Mutter DisplayConfig](https://gitlab.gnome.org/GNOME/mutter/-/blob/main/data/dbus-interfaces/org.gnome.Mutter.DisplayConfig.xml) 和 [XRandR 手册](https://man.archlinux.org/man/xrandr.1.en)。
