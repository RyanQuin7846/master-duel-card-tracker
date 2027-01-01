import argparse
import threading
import webbrowser

from . import i18n
from .capture import set_dpi_aware
from .i18n import tr
from .server import App, make_server


def main():
    i18n.use(i18n.system())
    ap = argparse.ArgumentParser(prog="mdtool", description=tr("Master Duel 持有卡记录工具"))
    ap.add_argument("--port", type=int, default=8777)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--replay", metavar=tr("文件夹"), help=tr("识别一组已保存的截图（按文件名排序的 PNG）"))
    args = ap.parse_args()
    set_dpi_aware()
    app = App()
    print(tr("正在准备卡片数据…"))
    app.open_cards()
    if app.fetching:
        print(tr("正在从 GitHub 下载 YGOPro3 的资源包，进度见界面"))
    else:
        print(app.library_error or tr("已载入 {0} 张卡图", len(app.library.ids)))
    if args.replay and app.library:
        app.start(args.replay)
    server = make_server(app, args.port)
    url = f"http://127.0.0.1:{args.port}"
    print(tr("界面地址：{0}\n关闭这个窗口即可退出。", url))
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        app.stop_fetch()


if __name__ == "__main__":
    main()
