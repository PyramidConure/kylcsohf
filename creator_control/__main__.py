import argparse
import logging
import sqlite3
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox

from .credentials import Vault
from .chat import ChatStore
from .db import Database, restore_database
from .studio_store import StudioStore
from .ui.main import APP_TITLE, Window
from .window_activation import activate_existing


def main():
    parser = argparse.ArgumentParser(description="Creator Control Center 2.0")
    default = Path(__file__).resolve().parent.parent / "data"
    parser.add_argument("--data-dir", type=Path, default=default)
    parser.add_argument("--restore", type=Path, help="Restore a backup into a new data directory")
    parser.add_argument("--studio", action="store_true", help="Open the film studio on startup")
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    try:
        root = args.data_dir.resolve()
        root.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(root / "ccc.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            if lock.error() != QLockFile.LockError.LockFailedError:
                raise ValueError(f"Не удалось получить доступ к рабочей папке. Проверьте права на запись.\n{root}")
            if args.restore:
                raise ValueError("Закройте приложение, использующее выбранную рабочую папку, перед восстановлением.")
            if activate_existing(lock, APP_TITLE):
                return 0
            raise ValueError("Рабочая база уже открыта. Проверьте панель задач или дождитесь запуска первого окна.")
        database_path = root / "creator.sqlite3"
        if args.restore:
            restore_database(args.restore, database_path)
        db = Database(database_path)
        ChatStore(db).recover()
        StudioStore(db).recover()
        handler = RotatingFileHandler(root / "activity.log", maxBytes=1_000_000, backupCount=2,
                                      encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger = logging.getLogger("creator_control")
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        workspace = db.setting("workspace_id")
        if not workspace:
            workspace = uuid4().hex
            db.settings({"workspace_id": workspace})
        window = Window(db, Vault(workspace))
        if args.studio:
            window.navigate("studio")
        window.show()
        return app.exec()
    except (OSError, ValueError, sqlite3.Error) as error:
        QMessageBox.critical(None, "Creator Control Center", str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
