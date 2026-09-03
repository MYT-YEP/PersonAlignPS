"""Routing wrapper. The complete 1.0.10 single-person server is unchanged."""
from pathlib import Path
import sys
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "multiperson"))
from server import RequestHandler, ESTIMATOR, HOST, PORT
from server_multi import MultiHandler, MultiApplication
from engine import VERSION


class UnifiedHandler(MultiHandler):
    def do_GET(self):
        if self.path != "/health":
            self._json(404, {"ok": False, "error": "Not found"})
            return
        try:
            ESTIMATOR.get()
            self._json(200, {"ok": True, "version": VERSION, "singleEngineVersion": "1.0.10",
                             "service": "人物自动对齐", "python": sys.version.split()[0],
                             "estimatorReady": True, "maxPeople": 4,
                             "multiOutputModes": ["original", "cutout"],
                             "capabilities": ["single", "operator-paired-multi"]})
        except Exception as exc:
            self._json(503, {"ok": False, "error": f"模型加载失败：{exc}"})

    def do_POST(self):
        if self.path.startswith("/multi/"):
            MultiHandler.do_POST(self)
        else:
            RequestHandler.do_POST(self)


def main():
    server = ThreadingHTTPServer((HOST, PORT), UnifiedHandler)
    server.daemon_threads = True
    server.application = MultiApplication()
    print(f"人物自动对齐 {VERSION}: http://{HOST}:{PORT}", flush=True)
    print("一人使用原 1.0.10 算法；两至四人按操作员配对。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
