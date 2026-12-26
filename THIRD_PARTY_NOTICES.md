# 第三方组件

本项目自身代码采用 [MIT License](LICENSE)，版权归麦芽糖的羟基所有。
此许可证不替代下列第三方软件、模型和翻译资源的许可证。

- Python: https://www.python.org/psf/license/
- Mac 版使用 Astral 提供的 [CPython 独立构建](https://github.com/astral-sh/python-build-standalone)，以及 [PyObjC](https://github.com/ronaldoussoren/pyobjc) 和 [Matplotlib](https://matplotlib.org/)。
- Mac 构建工具包括 [Zig](https://ziglang.org/)、[macholib](https://github.com/ronaldoussoren/macholib) 和 [Electron osx-sign](https://github.com/electron/osx-sign)。安装器不要求用户安装这些工具。
- Mac 版的 `assets.lock.json` 记录了下载地址、目标架构及 SHA-256。运行库和 wheel 内的许可文件保留在应用包内。已排除 MediaPipe 通用 wheel 中三个未使用的同名子目录内的占位扩展。
- MediaPipe 与其模型资源: https://github.com/google-ai-edge/mediapipe
- OpenCV / opencv-contrib-python: https://github.com/opencv/opencv-python
- NumPy: https://github.com/numpy/numpy
- SciPy: https://github.com/scipy/scipy
- JAX / jaxlib: https://github.com/jax-ml/jax
- Pillow（图标构建）: https://github.com/python-pillow/Pillow
- PyInstaller（服务打包）: https://pyinstaller.org/en/stable/license.html
- Inno Setup（安装器构建）: https://jrsoftware.org/isinfo.php
- Inno Setup 简体中文翻译: https://github.com/kira-96/Inno-Setup-Chinese-Simplified-Translation

`installer/lang/ChineseSimplified.isl` 保留了上游维护者信息。
重新构建和分发二进制文件时，应检查实际依赖版本、对应许可和所需的版权声明；
商业用途尤其应确认构建工具的授权要求。Photoshop 不包含在本项目中，用户需自行合法安装。
