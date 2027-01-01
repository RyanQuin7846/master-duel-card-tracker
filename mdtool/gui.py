"""Desktop window around the local interface."""
import ctypes
import logging
import sys
import threading
import webbrowser
import winreg

from . import capture, i18n
from .i18n import tr
from .paths import data_dir
from .server import App, make_server

_user = ctypes.windll.user32
NAME = "MD 持有卡记录"  # window title, translated when shown
WEBVIEW2 = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def message(text, flags=0x40):
    return _user.MessageBoxW(None, text, tr(NAME), flags | 0x10000)  # comes to the front


def has_webview2():
    for hive, prefix in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\"), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\"),
                         (winreg.HKEY_CURRENT_USER, "SOFTWARE\\")):
        try:
            with winreg.OpenKey(hive, prefix + WEBVIEW2) as k:
                if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            pass
    return False


def already_running():
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\MDCardTracker")
    if ctypes.windll.kernel32.GetLastError() != 183:
        return False
    _user.FindWindowW.restype = ctypes.c_void_p
    hwnd = next(filter(None, (_user.FindWindowW(None, n) for n in (NAME, *i18n.TABLE[NAME]))), None)
    if hwnd:
        _user.ShowWindow(ctypes.c_void_p(hwnd), 9)
        _user.SetForegroundWindow(ctypes.c_void_p(hwnd))
    return True


def run():
    folder = data_dir()
    logging.basicConfig(filename=folder / "app.log", filemode="w", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if sys.stderr is None:  # windowed build: keep tracebacks
        sys.stdout = sys.stderr = open(folder / "errors.log", "w", encoding="utf-8", buffering=1)
    if already_running():
        return
    capture.set_dpi_aware()
    app = App(folder)

    def prepare():
        app.open_cards()
        if "--replay" in sys.argv and app.library:  # development: read saved screenshots
            app.start(sys.argv[sys.argv.index("--replay") + 1])

    threading.Thread(target=prepare, daemon=True).start()
    server = make_server(app, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    logging.info("serving %s, data in %s", url, folder)

    if not has_webview2():
        webbrowser.open(url)
        message(tr("没有找到 WebView2，已改用浏览器显示界面。\n\n用完后点“确定”退出程序。"))
        return

    import webview
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window(tr(NAME), url, width=1280, height=860, min_size=(900, 600), background_color="#07060f")

    def pick():
        found = window.create_file_dialog(webview.FileDialog.FOLDER)
        return found[0] if found else ""

    def closing():
        if app.review:
            return message(tr("还有识别结果没有保存，确定退出吗？"), 0x31) == 1
        return True

    app.pick_folder, app.focus_game = pick, capture.focus_game
    app.language_changed = lambda: window.set_title(tr(NAME))
    window.events.closing += closing
    webview.start(gui="edgechromium")
    app.stop_fetch()
    if app.recorder:
        app.recorder.stop()


def main():
    i18n.use(i18n.system())
    try:
        run()
    except Exception as e:
        logging.exception("fatal")
        message(tr("程序出错，已退出：\n{0}\n\n详细信息在 data 文件夹的 app.log 里。", e), 0x10)
        raise SystemExit(1) from e


if __name__ == "__main__":
    main()
