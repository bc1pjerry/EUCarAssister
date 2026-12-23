"""Start the local dashboard. There is intentionally no CLI flag to enable driving."""

import argparse
from pathlib import Path
import sys

from PySide6.QtCore import QDir, QLockFile, QSettings, QStandardPaths, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from .drawing import logo
from .gui import Window


def main():
    parser = argparse.ArgumentParser(prog="EuroGo")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--live", action="store_true", help="以仅观察模式连接运行中的游戏")
    source.add_argument("--cab", action="store_true", help="以只读模式连接并开启车载 SR")
    source.add_argument("file", nargs="?", type=Path, help="打开本地截图、视频或 frames.jsonl")
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    # Keep the existing QStandardPaths settings directory and single-instance lock.
    app.setApplicationName("EUCarAssister")
    app.setApplicationDisplayName("欧卡助手")
    icon = Path(__file__).with_name("eurogo.ico")
    app.setWindowIcon(QIcon(str(icon)) if icon.is_file() else logo())
    QDir.setSearchPaths("euca", [str(Path(__file__).resolve().parent)])
    app.setStyle("Fusion")
    app.setStyleSheet(Path(__file__).with_name("desktop.qss").read_text(encoding="utf-8"))
    folder = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
    folder.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(folder / "dashboard.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.information(None, "欧卡助手", "已有实例运行或无法锁定配置目录。")
        return 1
    try:
        window = Window(QSettings(str(folder / "options.ini"), QSettings.IniFormat), cab=args.cab)
        if args.cab:
            window.setAttribute(Qt.WA_ShowWithoutActivating)
            window.showMinimized()
        else:
            window.show()
        window.start_source(args.live or args.cab, args.file)
        return app.exec()
    finally:
        lock.unlock()


if __name__ == "__main__":
    sys.exit(main())
