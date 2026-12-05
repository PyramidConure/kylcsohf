"""Editable screenplay panel for a film project's local draft."""

import codecs
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QFileDialog, QPlainTextEdit, QVBoxLayout, QWidget

from .common import button, describe, label, toolbar


class Screenplay(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.saved = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("Вставьте свой сценарий через Ctrl+V или начните писать здесь.")
        describe(self.editor, "Редактируйте сценарий прямо в поле. Текст сохраняется в проекте.",
                 name="Текст сценария")
        self.save_button = button("Сохранить сценарий", studio.guard(studio.flush_script), True,
                                  tip="Сохранить текущий текст в проекте. Можно нажать Ctrl+S.")
        self.save_button.setEnabled(False)
        layout.addLayout(toolbar(button("Вставить текст", self.paste,
                                        tip="Вставить текст из буфера в позицию курсора или выделенный фрагмент."),
                                 button("Открыть файл", studio.guard(self.import_file),
                                        tip="Загрузить сценарий из текстового файла TXT, Markdown или Fountain."),
                                 self.save_button))
        layout.addWidget(self.editor, 1)
        self.status = label("Автосохранение включено", "muted")
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(1400)
        self.timer.timeout.connect(studio.guard(self.save_when_idle))
        self.editor.textChanged.connect(self.mark_edited)
        shortcut = QShortcut(QKeySequence.StandardKey.Save, self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(studio.guard(studio.flush_script))

    def changed_text(self):
        text = self.editor.toPlainText()
        return text if text != self.saved else None

    def mark_edited(self):
        changed = self.changed_text() is not None
        self.status.setText("Есть изменения · автосохранение…" if changed else "Сценарий сохранён в проекте")
        self.save_button.setEnabled(changed)
        if changed:
            self.timer.start()
        else:
            self.timer.stop()

    def load(self, text):
        self.saved = text
        if self.editor.toPlainText() != text:
            self.editor.setPlainText(text)
        self.mark_edited()

    def save_when_idle(self):
        if self.studio.working or self.studio.window.worker:
            self.timer.start()
        else:
            self.studio.flush_script()

    def paste(self):
        self.editor.paste()
        self.editor.setFocus()

    def import_file(self):
        chosen, _ = QFileDialog.getOpenFileName(self, "Открыть сценарий", "",
                                                "Текст сценария (*.txt *.md *.fountain)")
        if not chosen:
            return
        path = Path(chosen)
        if path.stat().st_size > 2_000_000:
            raise ValueError("Выберите текстовый файл сценария размером до 2 МБ.")
        raw = path.read_bytes()
        utf16 = raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
        if path.suffix.casefold() not in {".txt", ".md", ".fountain"} or (not utf16 and b"\0" in raw):
            raise ValueError("Выберите текстовый файл TXT, Markdown или Fountain.")
        try:
            text = raw.decode("utf-16" if utf16 else "utf-8-sig")
        except UnicodeDecodeError:
            if utf16:
                raise ValueError("Не удалось прочитать файл сценария в UTF-16.") from None
            text = raw.decode("cp1251", errors="replace")
        if not text.strip():
            raise ValueError("В выбранном файле нет текста сценария.")
        if self.editor.toPlainText() and not self.studio.window.confirm(
                "Открыть сценарий", "Заменить текст редактора сценарием из выбранного файла?"):
            return
        self.editor.setPlainText(text)
        self.editor.setFocus()
        self.studio.flush_script()
