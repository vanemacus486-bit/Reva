# Reva Windows 安装、检查与迁移

## 推荐使用 Windows 安装程序

下载 `Reva-Setup-x64.exe`，双击后点「安装」，完成后点「打开 Reva」。用自己的抖音账号扫码登录，再同步喜欢和收藏。首次使用没有预设分类。

- **适用系统**　Windows 10 / 11 x64，需有 Microsoft Edge、WebView2 和 .NET Framework 4.7.2 或更高版本。缺组件时，安装程序提供微软的下载入口。补齐这些组件后可离线安装 Reva，登录、同步和在线播放仍需联网。
- **安装位置**　当前用户的 `%LOCALAPPDATA%\Programs\Reva`。安装程序自带独立的 Python 和运行依赖，无需管理员权限，不改系统 PATH。可在开始菜单打开 Reva，也可以在安装时选择创建桌面快捷方式。
- **修复与卸载**　先退出 Reva。重新运行安装程序可修复程序文件。通过 Windows「已安装的应用」卸载时会保留账号、登录信息和个人资料。请勿把用过的目录转发给别人。
- **从 ZIP 版迁移**　在旧版「设置 → 个人数据」中备份，关闭旧版。安装后使用同一账号登录并恢复备份。安装程序不会自动查找或导入旧目录。
- **便携使用**　在可写文件夹中运行 `Reva-Setup-x64.exe /PORTABLE`，会安装到与安装程序同级的 `Reva` 子目录，不注册开始菜单和卸载项。需要移除程序时，运行该目录内的 `Uninstall.exe`。

以下 `install.cmd`、`pip`、`-Check` 等步骤仅供手动安装 ZIP 版使用。安装程序版不需要也不包含这些脚本。

## 手动安装 ZIP 版

请下载 `Reva-Windows-x64.zip`。新资料库没有预设分类，登录后可按需要自行创建。使用过的安装目录含个人资料，请勿转发。

1. 选择「全部解压缩」，把 ZIP 完整解压到当前用户可写、路径较短的全新本地目录，例如用户目录下的 `Reva`。保留包内文件的相对位置，避免在压缩包预览、旧安装目录或 `Program Files` 中运行。
2. 双击解压后的 `install.cmd`。窗口会保留结果。若提示缺少前置软件，按窗口指引安装，再双击一次。
3. 在同一目录用下方的 `-Check` 命令复查。通过后双击同目录的 `Reva.exe`，确认能进入欢迎页或资料库。首次使用请在应用中用自己的账号扫码。

| 前置 | 用途 |
| --- | --- |
| x64 Windows 10 或 11（Intel / AMD 64 位），.NET Framework 4.7.2 或更新版 | 运行桌面宿主。此包面向 x64，32 位和 ARM64 不在支持范围内 |
| x64 Microsoft Edge WebView2 Evergreen Runtime | 显示桌面界面。与项目内 `desktop/runtime/` 的三份 SDK DLL 都需要 |
| Microsoft Edge Stable | Playwright 扫码及验证。沿用系统 Edge，无需运行 `playwright install` |
| 64 位 Python 3.12 或更新的 Python 3，推荐 3.14 | 创建项目 `venv`，按 `requirements.txt` 安装并检查依赖 |
| Node.js LTS（可选） | 用于需要 Node.js 的抖音网页签名功能（acrawler）。缺少 `node.exe` 时安装器仅提示。按需安装并加入 PATH 后，重新打开终端和 Reva |

发布包包含 `Reva.exe` 和三份项目 WebView2 SDK DLL。每台电脑本地创建 `venv`，常规安装首次补齐 Python 依赖通常需要访问 PyPI。安装脚本使用当前用户权限，系统前置软件按提示另行安装。

### 从本地 wheel 目录安装 Python 依赖

ZIP 不含 Python wheels。若目标机已装好上述系统前置软件，可提前从可信来源备齐 `requirements.txt` 所需的全部 wheels（含间接依赖），确保与 Windows x64 和目标机选用的 Python 版本匹配。在解压目录用 PowerShell 运行：

```powershell
.\install.cmd -Wheelhouse "C:\离线依赖\Reva wheels"
```

此模式使用 `--no-index`，只从指定目录安装 `.whl`。缺包或版本不匹配时会失败，不会回退到 PyPI。补齐本地 wheels 后重试，再运行下方的 `-Check` 复查。

## 只读检查

在 PowerShell 中进入发布目录后执行：

```powershell
.\install.cmd -Check
```

也可以直接调用 PowerShell 脚本，执行策略参数只在这次进程中生效：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Check
```

`-Check` 检查系统前置、发布文件、项目 SDK DLL、虚拟环境及 Python 依赖，并查看常见桌面快捷方式和当前用户的旧浏览器协议。它不联网下载、不启动 Reva 或 Edge，也不扫码、同步或读取库内容和登录资料。退出码 `0` 表示部署检查通过，`1` 表示有失败项。黄色提示单独出现时不影响退出码。通过后仍需在目标机打开应用确认界面可用，扫码、播放和同步需另行联网验证。

## 软件更新

v1.1.0 请从 [GitHub Releases](https://github.com/vanemacus486-bit/Reva/releases/latest) 下载完整安装包，关闭正在运行的 Reva 后再安装。本版没有配置 `reva-release.json`，不会自动检查更新。

只有带发行元数据的版本才会在启动后检查签名更新。通过校验的更新会在下次启动时安装。可以在安装目录创建空文件 `.reva-update/disabled` 停用检查和待安装更新。若启动失败，程序会尝试回退程序文件，回退范围不含资料库。详见[更新与恢复说明](https://github.com/vanemacus486-bit/Reva/blob/v1.1.0/docs/app-updates.md)。

## 升级、换路径或换电脑

- 换电脑时，优先在旧设备的「设置 → 个人数据」创建备份。新设备从完整发布包安装，用同一账号登录后恢复备份。备份仅在自己的可信设备间转移。
- 同机从 Bridge / Local Box 升级或更换目录时，先关闭旧版及后台同步并保留备份。从完整的同版配套文件开始，避免混用旧 EXE、前端资源或 Rust 构建器。需要保留原目录数据时，将 `douyin_data/`、`accounts/`、`.bridge-accounts.json`、`.browser-profile/` 和 `desktop/profile/` 成套保留。若正在恢复中断的账号事务，先在旧位置完成恢复。
- 换电脑时从新位置创建 `venv`。同一台电脑改目录时，安装器检查 `venv\Scripts\python.exe` 与 `pythonw.exe`。若虚拟环境失效，关闭 Reva，将 `venv` 改名为 `venv.old`，再跑安装。命令行日常操作用 `venv\Scripts\python.exe -m pip`，以免运行迁移前生成的旧 `pip.exe`。
- 从新目录的 `Reva.exe` 重新创建旧快捷方式。另行检查开始菜单、任务栏固定项和计划任务。桌面版直接启动和更新，浏览器版的 `tiktokbridge:` 才使用当前用户注册表。若仍使用浏览器版，已有协议的 `shell\open\command` 需指向新目录的 `update-launcher.vbs`，命令形如 `wscript.exe "C:\新路径\update-launcher.vbs" "%1"`。安装器保留注册表和快捷方式原状。
- 在新目录先跑 `install.cmd`，再跑 `install.cmd -Check`。应用首次启动可能更新本地派生页面。凭据失效时按应用提示重新验证或扫码。

## 安装与启动故障

| 现象 | 处理 |
| --- | --- |
| 缺少 EXE、配置、脚本或前端资源 | 把同一版本的完整 ZIP 重新解压到新的可写目录，再运行安装和复查 |
| WebView2 报错 | 缺系统 Runtime 时按提示安装 x64 Evergreen Runtime。`desktop/runtime` 下的 SDK DLL 随 ZIP 分发。使用 `-Wheelhouse` 时，缺 DLL 不会联网下载。请重新解压同版本的完整 ZIP，再运行安装和复查 |
| 找不到 Python 或 `venv` 损坏 | 按提示安装 x64 Python。若已有 `venv` 损坏，关闭 Reva，将它改名为 `venv.old` 后重跑安装 |
| `pip` 安装失败 | 看窗口中的具体错误，确认 PyPI 可访问、解压目录可写。若提示缺少 pip，保留并改名旧 `venv` 后重试 |
| 双击没打开新窗口或启动了旧版 | 同一目录重复启动会激活原窗口。若快捷方式打开的是旧版，从新目录直接启动 `Reva.exe` 并重建快捷方式 |
| 播放或账号服务连接不上 | 先关闭旧版、其他目录的 Reva 和仍在运行的同步任务，再从当前目录打开。默认回环端口 `127.0.0.1:9021` 用于播放，`127.0.0.1:9022` 用于账号服务。若仍报端口占用，从开始菜单搜索「资源监视器」，在「网络 → 侦听端口」按报错端口查进程，确认归属后正常退出对应程序，再重试。端口只在本机使用 |
| Windows 脚本被组织策略拦截 | 联系设备管理员，使用组织批准的运行方式 |

求助时只提供系统版本和位数、报错步骤及脱敏后的失败行。请勿发送账号目录、浏览器资料、Cookie、令牌、扫码截图、个人数据备份或完整日志。
