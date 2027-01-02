# Reva Windows 自动更新发布步骤

## 第一次启用

现有旧安装需要先装一次带更新入口、发行元数据和公钥的版本。未放置 `reva-release.json` 的普通构建不发起更新请求。源码目录、隔离测试目录和冒烟模式会跳过更新。运行中的 Reva 不替换自身文件，后台下载完成后，下次启动再安装。

发布前使用干净发行树，核对公开仓库名、稳定版本号和本次发行内容。开发目录有本机账号、缓存和未发布改动，不要打包整个目录。用于升级的 ZIP 必须与同版本安装器来自同一份程序快照。先把桌面入口、`reva_update.py`、发行工具、安装清单一同纳入发行树。

在交互式终端设置 `$Key` 为仓库外加密私钥文件路径，`$Repo` 为公开仓库的 `所有者/Reva`，`$Version` 为三段数字版本号。只在第一次发布时运行以下命令。工具会询问加密口令，拒绝覆盖已有密钥。私钥与口令分别离线备份，避免写入 Git 或发布附件。

```powershell
.\venv\Scripts\python.exe -I -B tools\sign_update.py keygen --key $Key
```

## 每次发布

以下命令在干净输出目录中逐条运行，每步退出码必须为 0。先同步版本信息并重建桌面宿主，生成含逐文件校验值的发行元数据，再制作 ZIP。若已存在同名 ZIP，使用打包工具的 `--replace-sha256` 核对原包或换用新发行目录。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File desktop\build.ps1 -Offline
.\venv\Scripts\python.exe -I -B tools\sign_update.py prepare --repo $Repo --version $Version --key $Key
.\venv\Scripts\python.exe -B tools\package_windows.py
.\venv\Scripts\python.exe -B tools\package_windows.py --verify
.\venv\Scripts\python.exe -I -B tools\sign_update.py sign --key $Key
```

若同时制作单文件安装程序，在有 `tools/build_setup.py` 的发行分支上沿用原打包流程。它通过 `package_windows.snapshot()` 取得文件，须确认实际安装目录包含同一份 `reva-release.json`、`reva_update.py` 和配套的 `Reva.exe`。程序字节发生变化后要重做 `prepare`、打包和签名。

发布工具不上传文件。使用 `vX.Y.Z` 标签创建草稿，先上传 `Reva-Windows-x64.zip` 和 `Reva-update.json`，复核后再设为最新稳定版。不可在同一版本号上更换内容，回退过的版本号会被本机拒绝。更新器只从所配置仓库的稳定版入口获取清单，按签名内的版本下载固定标签的 ZIP。清单中的 Ed25519 签名覆盖仓库、版本、长度和 SHA-256。该签名用于 Reva 自身的更新校验，不会改变 Windows 对安装器发布者的判断。

## 可自动安装的范围

仅支持原文件清单内的兼容更新，包括桌面 EXE、前端、Python 业务代码。文件增删、升级器自身、依赖清单、WebView2 DLL、EXE 配置、公钥或仓库变更需完整安装。自动更新不运行下载的安装脚本。发布前确保新版对用户数据的写入可被旧版读取，涉及不可逆迁移的版本不要推送到此更新渠道。

更新器核对原文件后，将要改的文件备份到 `.reva-update/previous.zip`，写入 `journal.json` 后逐文件原子替换并读回。原生宿主打开资料库、搜索初始化且两个本地服务就绪后写入 `healthy`。未确认成功就退出会触发程序回退。若在替换或恢复中断电，下次启动继续恢复。发现损坏的备份或恢复目标已被第三方修改时停止覆盖，保留现场。此时应从可信完整安装包修复，保留账号和个人资料。磁盘故障、系统损坏或可执行文件已经无法启动的场景仍可能需要手工修复。

## 离线回归

```powershell
.\venv\Scripts\python.exe -B -m unittest tests.test_app_update tests.test_install_windows
.\venv\Scripts\python.exe -B -m tests.test_app_update_desktop --desktop
.\venv\Scripts\python.exe -B -m tests.test_signed_update_desktop --desktop
```

桌面测试仅使用隔离的不可见 Windows 桌面。第一组桌面测试检查宿主交接、健康回执和延迟检查调用。第二组以临时密钥、本机编译的两个宿主和模拟发布响应运行完整更新器，用合成资料和回环服务验证签名安装与失败恢复。联网发布后仍需在独立发行副本上确认 GitHub 下载路径与真实稳定标签。
