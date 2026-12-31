# Reva · Windows x64

把抖音的收藏和喜欢整理到电脑上，按年份、季度或关键词找回以前看过的作品。

[下载 Reva-Windows-x64.zip](https://github.com/vanemacus486-bit/Reva/releases/download/v1.0.0/Reva-Windows-x64.zip) · [安装说明](docs/windows-deployment.md)

## 第一次使用

1. 将压缩包完整解压到一个可写的新文件夹。请保留各文件之间的相对位置。
2. 双击 `install.cmd`。按提示准备 64 位 Python 3.12 或更高版本、Microsoft Edge 和 WebView2 运行时。首次安装 Python 依赖通常需要联网。
3. 安装检查通过后双击 `Reva.exe`，用自己的抖音账号扫码登录，再同步收藏和喜欢。

新资料库没有账号、观看历史或预设分类。同步后，收藏和喜欢仍按来源展示。你可以随时新建自己的分类，设置规则或手动整理。

浏览已经同步的条目和已缓存的封面可以离线进行。登录、同步和播放在线内容需要网络。请勿把用过的程序目录转发给别人。

## 发布源码

此标签提供 Windows 版的 Python 运行代码、前端资源、桌面宿主源码和打包工具。可在 Windows PowerShell 运行 `desktop\build.ps1` 构建宿主。准备好 WebView2 SDK 后，运行 `python -B tools\package_windows.py` 打包，再运行 `python -B tools\package_windows.py --verify` 验证压缩包。
