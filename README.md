<div align="center">

<img src="docs/images/reva.png" width="88" alt="Reva" />

# Reva

**三年前点过的赞，不用从今天开始翻。**

把抖音的喜欢和收藏同步到 Windows 电脑，按年份、季度、标题或作者找回想看的作品。

**[下载 Windows x64 安装程序](https://github.com/vanemacus486-bit/Reva/releases/latest/download/Reva-Setup-x64.exe)** · [版本说明](https://github.com/vanemacus486-bit/Reva/releases/latest) · [安装指南](docs/windows-deployment.md) · [反馈问题](https://github.com/vanemacus486-bit/Reva/issues)

</div>

## 界面预览

| 按年份和季度翻看喜欢 | 全屏回看，随时隐藏控件 |
| :---: | :---: |
| [![Reva 喜欢页，右侧是年份与季度时间轴](docs/images/library.png)](docs/images/library.png) | [![Reva 全屏播放器，底部可切换播放模式和倍速](docs/images/player.png)](docs/images/player.png) |

预览使用演示数据，点击图片可放大。

## 从一点线索，找到那条视频

- **记得是哪年夏天？** 在右侧时间轴展开年份，选一个季度，扫一眼封面就能缩小范围。
- **只记得几个字？** 在「喜欢」或「收藏」里搜标题或作者名，不用记住全名。
- **想反复看某个动作？** 播放时按 `Q` 设起点，再按 `B` 设终点，循环看这一段。按 `E` 留个书签，下次直接跳回来。
- **随便看看？** 切到「漫游」，随机重看自己点过赞的作品。按 `M` 隐藏或显示控件，按 `F` 切换全屏。

## 第一次使用

1. 双击 [Reva-Setup-x64.exe](https://github.com/vanemacus486-bit/Reva/releases/latest/download/Reva-Setup-x64.exe)，点「安装」。**已内置 Python 和运行依赖，无需手动配置。**
2. 安装完成后打开 Reva，用自己的抖音账号扫码登录，按需同步喜欢和收藏。
3. 新资料库没有预设分类。想整理时点「分类」旁的 **＋**，自己命名、手动归类或设置规则。

适用于 **Windows 10 / 11 x64**。系统需要 Edge、WebView2 和 .NET Framework 4.7.2 或更高版本。缺少组件时可按提示安装。安装程序未签名，Windows 可能提示未知发布者，请核对[官方发布页](https://github.com/vanemacus486-bit/Reva/releases/latest)上的校验值。

已有旧版或需要手动安装？查看[迁移与安装指南](docs/windows-deployment.md)，或下载[手动安装 ZIP](https://github.com/vanemacus486-bit/Reva/releases/latest/download/Reva-Windows-x64.zip)。ZIP 版需要自己准备 Python。

## 数据与隐私

**断网后还能看什么？** 已同步的条目和缓存的封面可以离线浏览。登录、同步和播放在线视频需要联网。作品下架或权限变化后，可能无法播放。

**怎么分享给朋友？** 发[下载页](https://github.com/vanemacus486-bit/Reva/releases/latest)就好。用过的程序目录里有个人资料和登录信息，请勿打包转发。提交反馈前也请遮住账号信息。

<details>
<summary>从源码构建 Windows 版</summary>

仓库包含 Python 服务、前端资源、桌面宿主源码和打包工具。准备好 WebView2 SDK 后，在项目根目录用 Windows PowerShell 执行以下命令。

```powershell
.\desktop\build.ps1
python -B tools\package_windows.py
python -B tools\package_windows.py --verify
```

要生成自带运行环境的 `dist\Reva-Setup-x64.exe`，请使用干净的官方 CPython 3.14.9 x64、NSIS 3.13 和专用构建环境。进入干净的公开源码目录，确认 `makensis.exe` 在 PATH 中，再执行以下命令。安装依赖时需要联网或本地 wheel 缓存，后两步可离线运行。

```powershell
py -3.14 -m venv venv
.\venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
.\venv\Scripts\python.exe -I -S -B tools\bundle_runtime.py
.\venv\Scripts\python.exe -B tools\build_setup.py
```

运行时构建会核对依赖、许可文件和内置驱动，再从临时目录验证两个 Python 入口。请勿将日常使用的应用目录作为构建来源。

</details>

---

如果 Reva 帮你找回了一条惦记很久的视频，欢迎在右上角点个 **Star**。
