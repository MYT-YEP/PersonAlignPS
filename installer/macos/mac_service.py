"""Cocoa controller and supervised loopback worker for PersonAlignPS."""
from __future__ import annotations

import errno
import http.client
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import threading
import traceback

ROOT = Path(__file__).resolve().parent
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
NAME = "人物自动对齐本地服务"
ARCH = platform.machine()
HOST, PORT = "127.0.0.1", 8765
LOG = Path.home() / "Library/Logs/PersonAlignPS/service.log"
sys.path.insert(0, str(ROOT / "service"))
if sys.platform == "darwin":
    sys.path.extend([str(ROOT / "packages" / ARCH), str(ROOT / "packages/common")])
os.environ.update(PERSON_ALIGN_HOST=HOST, PERSON_ALIGN_PORT=str(PORT), MPLBACKEND="Agg")


def worker(test=False):
    from http.server import ThreadingHTTPServer

    if sys.platform == "darwin":
        models = ["packages/common/mediapipe/modules/pose_landmark/pose_landmark_heavy.tflite",
                  "multiperson/models/pose_landmarker_full.task"]
        if not all((ROOT / name).is_file() for name in models):
            raise RuntimeError("缺少模型文件，请重新安装完整的 Mac 版。")
    import mediapipe
    if mediapipe.__version__ != "0.10.21":
        raise RuntimeError("需要 MediaPipe 0.10.21，请重新安装 Mac 版。")
    from server_unified import ESTIMATOR, MultiApplication, UnifiedHandler
    from protocol import decode_packet, encode_packet

    # Reserve the port before model loading. Never probe or terminate another process.
    with ThreadingHTTPServer((HOST, 0 if test else PORT), UnifiedHandler) as server:
        server.daemon_threads = True
        server.application = MultiApplication()
        estimator = ESTIMATOR.get()
        server.application.ready()
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .15}, daemon=True)
        thread.start()

        def request(path, body=None):
            conn = http.client.HTTPConnection(HOST, server.server_port, timeout=15)
            try:
                conn.request("GET" if body is None else "POST", path, body)
                response = conn.getresponse()
                raw = response.read()
                if response.status != 200:
                    raise RuntimeError(f"{path} HTTP {response.status}")
                return raw
            finally:
                conn.close()

        try:
            health = json.loads(request("/health"))
            if not (health.get("ok") and health["version"] == VERSION and health["estimatorReady"]
                    and health["maxPeople"] == 4 and health["multiOutputModes"] == ["original", "cutout"]):
                raise RuntimeError("本地服务版本或模型检查失败。")
            if test:
                data = bytes([80, 95, 110, 255]) * (16 * 16)
                meta = dict(width=16, height=16, components=4, byteLength=len(data),
                            bounds=dict(left=0, top=0, right=16, bottom=16))
                packet = encode_packet(dict(source=meta, matrix=[[1,0,0],[0,1,0],[0,0,1]],
                                            document=dict(width=16, height=16), interpolation="nearest"), data)
                header, pixels = decode_packet(request("/warp", packet))
                if not header["ok"] or pixels != data:
                    raise RuntimeError("像素回写自检失败。")
                print(f"PASS {ARCH} {VERSION} single / multi / health / warp", flush=True)
            else:
                print("PERSONALIGN_READY", flush=True)
                # Losing the owning app closes this pipe, including on a forced quit.
                while os.read(0, 1):
                    pass
        finally:
            server.shutdown()
            thread.join()
            if test:
                estimator.close()
                server.application.detector.close()


def launch_window():
    import AppKit as kit
    import objc
    from Foundation import NSObject, NSMakeRect, NSURL
    from PyObjCTools import AppHelper

    class ServiceWindow(NSObject):
        process = None

        def applicationDidFinishLaunching_(self, notification):
            mask = (kit.NSWindowStyleMaskTitled | kit.NSWindowStyleMaskClosable
                    | kit.NSWindowStyleMaskMiniaturizable)
            window = kit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, 460, 246), mask, kit.NSBackingStoreBuffered, False)
            self.window = window
            window.setTitle_(NAME)
            window.setReleasedWhenClosed_(False)
            view = window.contentView()

            def label(text, frame, font):
                field = kit.NSTextField.wrappingLabelWithString_(text)
                field.setFont_(font)
                field.setFrame_(NSMakeRect(*frame))
                view.addSubview_(field)
                return field

            icon = kit.NSImageView.alloc().initWithFrame_(NSMakeRect(21, 157, 66, 66))
            icon.setImage_(kit.NSImage.alloc().initWithContentsOfFile_(str(ROOT / "PersonAlign.icns")))
            icon.setImageScaling_(kit.NSImageScaleProportionallyUpOrDown)
            view.addSubview_(icon)
            self.status = label("", (101, 188, 344, 28), kit.NSFont.boldSystemFontOfSize_(19))
            self.address = label(f"{HOST}:{PORT}   ·   {ARCH}   ·   v{VERSION}",
                                 (101, 163, 339, 21), kit.NSFont.systemFontOfSize_(13))
            self.address.setTextColor_(kit.NSColor.secondaryLabelColor())
            self.detail = label("", (27, 93, 408, 54), kit.NSFont.systemFontOfSize_(14))
            maker = label("麦芽糖的羟基", (27, 67, 330, 20), kit.NSFont.systemFontOfSize_(12))
            maker.setTextColor_(kit.NSColor.secondaryLabelColor())

            def button(title, selector, left, width):
                control = kit.NSButton.buttonWithTitle_target_action_(title, self, selector)
                control.setFrame_(NSMakeRect(left, 18, width, 34))
                view.addSubview_(control)
                return control

            button("显示面板文件", "reveal:", 18, 135)
            button("查看日志", "logs:", 152, 100)
            self.toggle = button("停止服务", "toggleService:", 326, 116)
            window.center()
            window.makeKeyAndOrderFront_(None)
            kit.NSApp().activateIgnoringOtherApps_(True)
            self.start_worker()

        def applicationShouldTerminateAfterLastWindowClosed_(self, app):
            return True

        def applicationWillTerminate_(self, notification):
            self.stop_worker()

        def reveal_(self, sender):
            folder = ROOT / f"PersonAlignPS-{VERSION}"
            kit.NSWorkspace.sharedWorkspace().activateFileViewerSelectingURLs_([NSURL.fileURLWithPath_(str(folder))])

        def logs_(self, sender):
            kit.NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(LOG)))

        def toggleService_(self, sender):
            if self.process is None:
                self.start_worker()
            else:
                self.stop_worker()
                self.display("服务已停止", "重新启动服务后，请在 Photoshop 面板中重新检测人物。")

        @objc.python_method
        def display(self, status, detail, color=None):
            self.status.setStringValue_(status)
            self.status.setTextColor_(color or kit.NSColor.labelColor())
            self.detail.setStringValue_(detail)
            self.toggle.setTitle_("停止服务" if self.process else "启动服务")

        @objc.python_method
        def stop_worker(self):
            proc, self.process = self.process, None
            if proc is not None:
                proc.stdin.close()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.terminate()

        @objc.python_method
        def start_worker(self):
            try:
                proc = subprocess.Popen([sys.executable, "--serve"], cwd=ROOT,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                        errors="replace")
                self.process = proc
                self.display("正在加载模型", "正在检查单人、多人模型及本地连接，首次启动可能需要一些时间。")
                threading.Thread(target=self.watch, args=(proc,), daemon=True).start()
            except OSError as exc:
                self.display("启动失败", str(exc), kit.NSColor.systemRedColor())

        @objc.python_method
        def watch(self, proc):
            try:
                with LOG.open("a", encoding="utf-8") as log, proc.stdout:
                    for line in proc.stdout:
                        log.write(line)
                        log.flush()
                        if line.strip() == "PERSONALIGN_READY":
                            AppHelper.callAfter(self.ready, proc)
            finally:
                AppHelper.callAfter(self.ended, proc, proc.wait())

        @objc.python_method
        def ready(self, proc):
            if proc is self.process:
                copies = Path("/Applications").glob(
                    f"Adobe Photoshop 20*/Plug-ins/PersonAlignPS-{VERSION}/manifest.json")
                if any(copies):
                    detail = "可最小化此窗口。关闭窗口会停止服务。"
                else:
                    detail = "未在标准目录找到面板。点“显示面板文件”，将选中的文件夹复制到 Photoshop 的 Plug-ins 目录。"
                self.display("服务已就绪", detail, kit.NSColor.systemGreenColor())

        @objc.python_method
        def ended(self, proc, code):
            if proc is not self.process:
                return
            self.process = None
            proc.stdin.close()
            detail = ("端口 8765 已被占用。请先退出旧服务或占用此端口的程序。"
                      if code == 48 else f"服务已退出（{code}）。请查看日志，检查模型和运行库。")
            self.display("服务未运行", detail, kit.NSColor.systemRedColor())

    app = kit.NSApplication.sharedApplication()
    app.setActivationPolicy_(kit.NSApplicationActivationPolicyRegular)
    delegate = ServiceWindow.alloc().init()
    app.setDelegate_(delegate)
    menu = kit.NSMenu.alloc().init()
    item = menu.addItemWithTitle_action_keyEquivalent_("", None, "")
    submenu = kit.NSMenu.alloc().init()
    submenu.addItemWithTitle_action_keyEquivalent_("退出" + NAME, "terminate:", "q")
    item.setSubmenu_(submenu)
    app.setMainMenu_(menu)
    app.run()


if __name__ == "__main__":
    if sys.argv[1:] in (["--self-test"], ["--serve"]):
        try:
            worker(test=sys.argv[1] == "--self-test")
        except OSError as exc:
            traceback.print_exc()
            sys.exit(48 if exc.errno == errno.EADDRINUSE else 1)
    else:
        os.umask(0o077)
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 2_000_000:
            LOG.replace(LOG.with_suffix(".old.log"))
        with LOG.open("a", encoding="utf-8") as stream:
            try:
                launch_window()
            except Exception:
                traceback.print_exc(file=stream)
                subprocess.run(["/usr/bin/osascript", "-e",
                                'display alert "人物自动对齐本地服务无法启动" message "请查看用户资源库的 Logs/PersonAlignPS/service.log。"'])
                raise
