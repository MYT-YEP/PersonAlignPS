# PersonAlignPS v1.0.10

人物自动对齐 Photoshop 插件，由麦芽糖的羟基制作，项目源码采用 MIT 许可证。

## 下载与安装

下载下方 `PersonAlignPS-1.0.10-Setup.exe`，关闭 Photoshop 后运行安装器。
确认 Photoshop 安装目录中包含 `Photoshop.exe`，安装后双击桌面“人物自动对齐本地服务”，
保持窗口开启，再从 Photoshop“增效工具 > 人物自动对齐”打开面板。

- Windows x64 安装包，185,504,802 字节（约 176.91 MiB）。
- 包含独立 Python 3.12 运行时、算法依赖和模型，不需另行安装 Python。
- 将手工插件 ZIP 直接解压到所选 Photoshop 的 `Plug-ins`，不调用 Creative Cloud。
- 服务默认安装到 `%ProgramData%\MaltoseHydroxyl\PersonAlignPS`。
- 保留脸部优先和整体轮廓两个选项；仅几何对齐，不换脸、不生成或修复人物。

SHA256:

```text
45FB7F979EF86BAF6547F13DA5A19C783FCC0825A1470A38C9A67A13D580D448
```

## 验证范围

这是作者在 2026-07-30 构建的原安装器，此次发布未修改或重新打包 EXE。
此前完成了本机 PS 2026 路径安装、插件文件哈希、快捷方式、独立服务健康检查及样片对齐测试。
最后一轮仅新增许可证和多版本 PS 选择逻辑后的覆盖安装未再次执行。
未在全新 Windows 电脑或所有 Photoshop 版本上验证，不能保证所有环境及姿态都达到相同精度。

安装器未做 Authenticode 签名，Windows 可能提示未知发布者。仅从可信来源下载，
核对校验值；不要为安装关闭系统防护。使用前备份现有同名插件，安装器会覆盖它。
已有本地服务时先关闭旧服务，避免 `8765` 端口冲突。

版权私钥、虚拟环境、运行日志和私人测试照片不包含在开源仓库中。
