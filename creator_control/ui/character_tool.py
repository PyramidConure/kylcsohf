"""Create a project character from chat and manage reusable character prompts."""

import sqlite3
from pathlib import Path

from PySide6.QtCore import QSize, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget,
)

from ..studio import CARD_FIELDS, REFERENCE_LIMIT
from ..studio_media import IMAGE_SUFFIXES, import_media, project_folder
from ..studio_store import uid
from .common import button, choices, describe, label, scroll, toolbar
from .studio_widgets import FIELD_HELP, Inspector, MediaPreview, image_icon


class CharacterPrompts(QWidget):
    changed = Signal(list)

    def __init__(self):
        super().__init__()
        self.rows = []
        box = QVBoxLayout(self)
        box.addWidget(label("Сохраняйте отдельные инструкции для портрета, полного роста, одежды или эмоций.", "muted"))
        row = QHBoxLayout()
        self.list = describe(QListWidget(), "Выберите промт для просмотра и редактирования.", name="Промты персонажа")
        self.list.setMinimumWidth(140)
        self.list.currentRowChanged.connect(self.update_preview)
        self.list.itemDoubleClicked.connect(lambda _item: self.edit())
        row.addWidget(self.list, 2)
        self.preview = QPlainTextEdit()
        self.preview.setAccessibleName("Текст выбранного промта")
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("Выберите промт или добавьте свой.")
        row.addWidget(self.preview, 3)
        box.addLayout(row, 1)
        self.edit_button = button("Правка", self.edit, tip="Изменить название или текст выбранного промта.")
        self.copy = button("Копировать", lambda: QGuiApplication.clipboard().setText(self.selected_text()),
                           tip="Скопировать выбранный промт целиком.")
        self.remove = button("Убрать", self.remove_prompt, tip="Удалить выбранный промт из карточки.")
        add = button("+ Промт", lambda: self.edit(new=True), True,
                     tip="Добавить именованную инструкцию для этого персонажа.")
        box.addLayout(toolbar(add, self.edit_button, self.copy, self.remove))
        self.update_preview()

    def load(self, rows, selected=0):
        self.rows = list(rows)
        self.list.clear()
        self.list.addItems([row["title"] for row in self.rows])
        if self.rows:
            self.list.setCurrentRow(min(max(0, selected), len(self.rows) - 1))
        self.update_preview()

    def selected_text(self):
        index = self.list.currentRow()
        return self.rows[index]["text"] if index >= 0 else ""

    def update_preview(self, *_):
        text = self.selected_text()
        self.preview.setPlainText(text)
        for control in (self.edit_button, self.copy, self.remove):
            control.setEnabled(bool(text))

    def set_rows(self, rows, index):
        self.load(rows, index)
        self.changed.emit(self.rows)

    def edit(self, *, new=False):
        index = self.list.currentRow()
        if not new and index < 0:
            return
        initial = {} if new else self.rows[index]
        form = Inspector(self, "Новый промт персонажа" if new else "Правка промта персонажа")
        form.resize(565, 355)
        form.text("title", "Название", initial.get("title", ""), tip="Например, «Портрет анфас».")
        form.text("text", "Промт", initial.get("text", ""), multiline=True,
                  tip="Напишите инструкцию, которую сможете повторно использовать в чате или генераторе.")
        form.widgets["text"].setFixedHeight(176)
        try:
            while form.exec() == QDialog.DialogCode.Accepted:
                values = form.values()
                if all(values.values()):
                    break
                QMessageBox.warning(form, "Промт персонажа", "Заполните название и текст промта.")
            else:
                return
            rows = list(self.rows)
            if new:
                index = len(rows)
                rows.append(values)
            else:
                rows[index] = values
            self.set_rows(rows, index)
        finally:
            form.deleteLater()

    def remove_prompt(self):
        index = self.list.currentRow()
        if index >= 0:
            self.set_rows(self.rows[:index] + self.rows[index + 1:], index)


class CharacterTool(QDialog):
    def __init__(self, parent, store, active, before_save):
        super().__init__(parent)
        self.store = store
        self.before_save = before_save
        self.result_card = None
        self.fields = {}
        self.sources = []
        self.setWindowTitle("Создать персонажа")
        self.resize(800, 635)
        box = QVBoxLayout(self)
        box.addWidget(label("Персонаж для видеопроекта", "section"))
        box.addWidget(label("Заполните паспорт героя, добавьте изображения и сохраните промты для следующих кадров.",
                            "muted"))
        project_row = QFormLayout()
        self.project = QComboBox()
        project_row.addRow("Видеопроект", describe(self.project, "Карточка появится в библиотеке этого проекта.",
                                                 name="Видеопроект"))
        self.project_title = QLineEdit()
        self.project_title.setPlaceholderText("Название нового проекта")
        self.project_title.setMaxLength(120)
        self.project_title.setAccessibleName("Название нового проекта")
        project_row.addRow("Название", self.project_title)
        self.project_format = QComboBox()
        choices(self.project_format, (("16:9 · Фильм", "16:9"), ("9:16 · Shorts и Reels", "9:16")))
        project_row.addRow("Формат", self.project_format)
        self.project_row = project_row
        self.load_projects(active)
        self.project.currentIndexChanged.connect(self.update_project_fields)
        box.addLayout(project_row)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.create_passport(), "1. Паспорт")
        self.tabs.addTab(self.create_references(), "2. Референсы")
        self.prompts = CharacterPrompts()
        self.prompts.changed.connect(lambda rows: self.tabs.setTabText(2, f"3. Промты · {len(rows)}"))
        self.tabs.addTab(self.prompts, "3. Промты")
        box.addWidget(self.tabs, 1)
        self.status = label("", "muted")
        self.status.hide()
        box.addWidget(self.status)
        actions = QHBoxLayout()
        self.open_card = QCheckBox("Открыть карточку в студии")
        actions.addWidget(self.open_card)
        actions.addStretch(1)
        actions.addWidget(button("Отмена", self.reject))
        actions.addWidget(button("Сохранить персонажа", self.accept, True))
        box.addLayout(actions)
        self.fields["name"].setFocus()

    def load_projects(self, selected):
        projects = self.store.projects()
        rows = [(row["title"], row["id"]) for row in projects]
        if selected is None and rows:
            selected = rows[0][1]
        choices(self.project, [*rows, ("+ Новый видеопроект", None)], selected)
        self.update_project_fields()

    def update_project_fields(self, *_):
        new = self.project.currentData() is None
        self.project_row.setRowVisible(self.project_title, new)
        self.project_row.setRowVisible(self.project_format, new)

    def create_passport(self):
        panel = QWidget()
        form = QFormLayout(panel)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for key, title in CARD_FIELDS["characters"].items():
            if key == "name":
                field = QLineEdit()
                field.setMaxLength(120)
                field.setPlaceholderText("Например, Алиса")
            elif key in {"description", "look"}:
                field = QPlainTextEdit()
                field.setFixedHeight(66)
            else:
                field = QLineEdit()
                field.setMaxLength(1000)
            form.addRow(title, describe(field, FIELD_HELP.get(key, f"Опишите параметр «{title}»."), name=title))
            self.fields[key] = field
        self.lock = QCheckBox("Character Lock · использовать референсы в кадрах")
        form.addRow(describe(self.lock, "Когда герой привязан к кадру, передаёт его референсы генератору."))
        return scroll(panel)

    def create_references(self):
        panel = QWidget()
        box = QVBoxLayout(panel)
        box.addWidget(label(f"До {REFERENCE_LIMIT} изображений PNG, JPG или WebP. "
                            "Первый референс станет обложкой. Генерация с ИИ доступна в сохранённой карточке.", "muted"))
        row = QHBoxLayout()
        self.references = QListWidget()
        self.references.setAccessibleName("Изображения персонажа")
        self.references.setIconSize(QSize(62, 44))
        self.references.currentRowChanged.connect(self.update_reference)
        self.reference_preview = MediaPreview()
        row.addWidget(self.references, 2)
        row.addWidget(self.reference_preview, 3)
        box.addLayout(row, 1)
        self.add_files = button("+ Изображения", self.choose_references, True,
                                tip="Можно выбрать сразу несколько изображений, например анфас, профиль и полный рост.")
        self.primary = button("Сделать основным", self.make_primary, tip="Поднять выбранное изображение на первое место.")
        self.remove = button("Убрать", self.remove_reference, tip="Исключить выбранный файл из новой карточки.")
        box.addLayout(toolbar(self.add_files, self.primary, self.remove))
        self.update_reference()
        return panel

    def choose_references(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Выберите референсы", "",
                                                "Изображения (*.png *.jpg *.jpeg *.webp)")
        if not files:
            return
        skipped = self.add_references(files)
        self.show_status(f"Пропущено файлов: {skipped}. Проверьте формат, читаемость и лимит." if skipped else "")

    def add_references(self, files):
        skipped = 0
        for source in map(Path, files):
            if source in self.sources:
                continue
            if (len(self.sources) >= REFERENCE_LIMIT or source.suffix.lower() not in IMAGE_SUFFIXES
                    or image_icon(source).isNull()):
                skipped += 1
            else:
                self.sources.append(source)
        self.refresh_references(self.references.currentRow())
        return skipped

    def refresh_references(self, selected):
        self.references.blockSignals(True)
        self.references.clear()
        for index, source in enumerate(self.sources):
            item = QListWidgetItem(image_icon(source), ("Основной · " if index == 0 else "") + source.name)
            item.setToolTip(source.name)
            self.references.addItem(item)
        self.references.setCurrentRow(min(max(0, selected), len(self.sources) - 1))
        self.references.blockSignals(False)
        self.tabs.setTabText(1, f"2. Референсы · {len(self.sources)}")
        self.update_reference()

    def update_reference(self, *_):
        index = self.references.currentRow()
        self.reference_preview.show_file(self.sources[index] if index >= 0 else None, "Выберите изображение")
        self.add_files.setEnabled(len(self.sources) < REFERENCE_LIMIT)
        self.primary.setEnabled(index > 0)
        self.remove.setEnabled(index >= 0)

    def make_primary(self):
        index = self.references.currentRow()
        if index > 0:
            self.sources.insert(0, self.sources.pop(index))
            self.refresh_references(0)

    def remove_reference(self):
        index = self.references.currentRow()
        if index >= 0:
            self.sources.pop(index)
            self.refresh_references(index)

    def show_status(self, text):
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def save_character(self):
        values = {key: (field.toPlainText() if isinstance(field, QPlainTextEdit) else field.text()).strip()
                  for key, field in self.fields.items()}
        if not values["name"]:
            self.tabs.setCurrentIndex(0)
            self.fields["name"].setFocus()
            raise ValueError("Введите имя персонажа.")
        identifier = self.project.currentData()
        if identifier is None:
            identifier = self.store.create(self.project_title.text(),
                                           {"формат и длительность": self.project_format.currentData()},
                                           resolution="1080p")
            self.load_projects(identifier)
        self.before_save(identifier)
        revision, state = self.store.project(identifier)
        if any(card["name"].casefold() == values["name"].casefold() for card in state["characters"]):
            raise ValueError("В этом проекте уже есть персонаж с таким именем. Укажите другое имя.")
        refs = []
        folder = project_folder(self.store.db, identifier) if self.sources else None
        try:
            for path in self.sources:
                if image_icon(path).isNull():
                    raise ValueError(f"Файл «{path.name}» больше нельзя прочитать. Проверьте референсы.")
                refs.append(import_media(folder, path, IMAGE_SUFFIXES))
            card = values | {"id": uid(), "locked": self.lock.isChecked(), "prompts": self.prompts.rows,
                             "reference": refs[0] if refs else "", "references": refs}
            state["characters"].append(card)
            self.store.save(identifier, revision, state, f"Создан персонаж «{card['name']}» из ИИ-чата")
        except Exception:
            for name in refs:
                (folder / name).unlink(missing_ok=True)
            raise
        return identifier, card

    def accept(self):
        try:
            self.result_card = self.save_character()
        except (ValueError, OSError) as error:
            self.show_status(str(error))
        except sqlite3.Error:
            self.show_status("Не удалось сохранить персонажа. Проверьте доступ к базе проекта и повторите.")
        else:
            super().accept()
