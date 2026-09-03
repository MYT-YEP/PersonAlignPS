# 从源码运行与构建

## 运行本地服务

使用 Windows x64 和 Python 3.12。将仓库克隆到完整路径均为 ASCII 字符的目录，
例如 `C:\Dev\PersonAlignPS`。中文用户名下的桌面也可能触发 MediaPipe 模型路径问题。

在项目根目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --requirement service\requirements.txt
.\.venv\Scripts\python.exe -c "import mediapipe as mp; p=mp.solutions.pose.Pose(static_image_mode=True, model_complexity=2, enable_segmentation=True); p.close()"
.\multiperson\install-model.ps1
.\.venv\Scripts\python.exe service\server_unified.py
```

首次安装依赖和准备 Pose Heavy 模型需要联网。常规对齐请求在本机处理。
服务默认监听 `127.0.0.1:8765`，请勿将其公开到局域网或互联网；当前协议没有认证。
已有服务占用该端口时，应先关闭旧服务，不要同时启动两份。

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node --check plugin\index.js
```

Node.js 仅用于面板脚本语法检查，不是运行插件的必要条件。
单元测试使用合成数据，不需要作者的私人测试照片。

## 构建插件与安装器

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\package.ps1
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.16.0
powershell.exe -NoProfile -ExecutionPolicy Bypass -File installer\build_service.ps1
```

安装 Inno Setup 6，然后用其 `ISCC.exe` 编译：

```powershell
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" installer\PersonAlignPS.iss
```

如果 Inno Setup 安装在其他目录，请替换编译器路径。
输出为 `installer\output\PersonAlignPS-2.0.0-Setup.exe`。多人源码与模型安装脚本在 `multiperson/`；打包时内置多人模型。
`installer\build_installer.ps1` 可以串联服务和安装器构建，但要求上述编译器路径，
且需要事先运行 `scripts\package.ps1` 生成手工插件 ZIP。

仓库保留发布时的安装器逻辑；依赖的间接版本未完全锁定，重新构建的 EXE
不保证与已发布 EXE 逐字节一致。正式分发前需自行验证安装、升级、卸载与目标 PS 版本。
Inno Setup、Python、模型及其他第三方依赖遵循各自许可，详见 [第三方说明](../THIRD_PARTY_NOTICES.md)。

## 版权记录

`plugin\copyright.dat` 是作者原有的加密版权记录，不是插件运行所需的授权锁。
运行、测试与打包均不需要私钥。`scripts\verify-copyright.ps1` 仅供持有原私钥的作者使用。
请勿提交私钥、签名证书、访问令牌、虚拟环境或含用户资料的日志。
