# 人物自动对齐 2.0.0 · Mac 兼容版

普通用户请看同目录的[使用说明](使用说明.txt)。这是基于 [Windows v2.0.0](https://github.com/MYT-YEP/PersonAlignPS/tree/v2.0.0) 的独立 Mac 测试包，保留单人 1.0.10 代码及多人 2.0.0 的配对和输出逻辑。主仓库中的 `plugin` 保持 Windows 原样，构建时将 Mac 专用的主机适配层加入交付面板。

## 运行范围

安装器和本地服务以 macOS 14.5 为下限。用于检测的 MediaPipe 0.10.21 通用库在两个架构的 Mach-O 头中都标记了这个最低系统版本。面板声明的最低 Photoshop 版本是 24.4。部分 2023 构建中像素接口仍在测试阶段，建议优先用 2024 至 2026。参见 [Adobe Imaging API 更新记录](https://developer.adobe.com/photoshop/uxp/ps_reference/changelog/)。

安装器在当前启动磁盘的应用程序目录安装服务，查找 Photoshop 2023 至 2026，向匹配版本的 [Plug-ins 目录](https://helpx.adobe.com/photoshop/desktop/troubleshoot/tool-feature-issues/photoshop-plug-in-folder-locations.html) 复制面板。该方式沿用原项目的文件夹安装方案。自定义位置需手动拷贝，实际加载取决于对应的 UXP 宿主。

## 构建

从项目根目录运行。构建机需 Python 3.12、Node.js 22.12 以上、npm 和 curl。首次构建要联网，安装及运行不需要下载模型或依赖。

```sh
python -m pip install packaging Pillow
python -m pip install --target installer/build/macos/tools ziglang==0.14.1 macholib==1.16.3 altgraph==0.17.4
npm ci --prefix installer/macos --ignore-scripts
python -X utf8 installer/macos/assets.py
python -X utf8 installer/macos/build.py
python -X utf8 installer/macos/verify.py
python -X utf8 installer/macos/test_install.py
```

本地缓存放在 `installer/build/macos` 下。下载脚本按 `assets.lock.json` 核对 SHA-256。只在主动调整依赖时使用 `--refresh`，并复核生成的新清单。构建脚本只刷新专用暂存目录下的同名应用。输出在 `release/macOS`，包括通用 PKG、单独面板、Mac 构建源码、使用说明与校验值。源码包采用文件清单，排除私钥、环境、日志、照片及下载缓存。

## 结构

- 原生启动程序为 Universal Mach-O，动态加载对应架构的独立 CPython。它不使用系统 Python、用户的 site-packages 或环境中的 Python 路径。
- PyObjC 服务窗口监管独立工作进程。只监听 127.0.0.1 的 8765 端口。初始化单人和多人模型并通过 HTTP 检查后才显示就绪。关闭窗口会通知进程结束。
- 保留 MediaPipe 视觉所需依赖。未打包与本插件路径无关的生成模型转换、声音采集和训练依赖。macOS 安装目录下不需要 pip。
- 面板放在应用内的 `Contents/Resources/PersonAlignPS-2.0.0`。安装脚本跳过无关同名目录，同一插件不同内容的旧副本备份在 Photoshop 目录下隐藏的 `.personalign.*` 中。不会修改 Photoshop.app。

## 验证

在有同版本 NumPy 和 OpenCV 的环境下执行以下命令。面板回归测试使用 Playwright 和 Edge 模拟宿主，可把环境变量 `PERSON_ALIGN_PANEL` 指向生成的面板目录。

```sh
python -m unittest discover -s tests -v
python -m unittest discover -s multiperson/tests -v
node multiperson/tests/test_panel.cjs
```

Mac 上安装完成后可运行以下自检。该检查使用临时回环端口，加载单人和多人模型，用合成像素测试回写协议。

```sh
"/Applications/人物自动对齐本地服务.app/Contents/MacOS/PersonAlignService" --self-test
```

交叉构建检查覆盖原生库加载路径、芯片架构、系统版本、包结构和文件摘要。正式分发前应分别在两类 Mac 上验证首次安装、升级、启动与停止、Photoshop 加载、单人和多人读写。当前包未用 Apple Developer ID 签名或公证。请参考 [Apple 分发说明](https://developer.apple.com/macos/distribution/) 安排正式签名和公证。
