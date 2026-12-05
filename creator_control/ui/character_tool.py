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


PASSPORT_EXAMPLE = {
    "name": "Кира",
    "description": "Проводница ночного поезда. Ищет владельца забытых часов до конечной станции.",
    "look": "Тёмное каре, карие глаза, веснушки. Небольшой шрам над левой бровью.",
    "angles": "Анфас, левый профиль и три четверти.",
    "emotions": "Собранность, лёгкая тревога, короткая улыбка.",
    "wardrobe": "Синяя форма, белая рубашка, серебристый значок.",
    "voice": "Низкий мягкий тембр, спокойный темп, паузы перед важными словами.",
}
PORTRAIT_TEMPLATE = {
    "title": "Портрет анфас",
    "text": "Создай портрет персонажа по паспорту и основному референсу. "
            "Камера на уровне глаз, кадр по плечи, нейтральное выражение, мягкий рассеянный свет. "
            "Сохрани черты лица, причёску и одежду. Простой фон без текста.",
}


class CharacterPrompts(QWidget):
    changed = Signal(list)

    def __init__(self):
        super().__init__()
        self.rows = []
        box = QVBoxLayout(self)
        intro = QHBoxLayout()
        intro.addWidget(label("Промт описывает кадр. Укажите ракурс, свет и детали, которые нужно сохранить.", "muted"), 1)
        intro.addWidget(button("Шаблон портрета", lambda: self.edit(new=True, template=PORTRAIT_TEMPLATE),
                               tip="Открыть готовую инструкцию. Её можно изменить перед сохранением."))
        box.addLayout(intro)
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

    def edit(self, *, new=False, template=None):
        index = self.list.currentRow()
        if not new and index < 0:
            return
        initial = (template or {}) if new else self.rows[index]
        form = Inspector(self, "Новый промт персонажа" if new else "Правка промта персонажа")
        form.resize(565, 355)
        form.text("title", "Название", initial.get("title", ""), tip="Например, «Портрет анфас».")
        form.text("text", "Промт", initial.get("text", ""), multiline=True,
                  tip="Напишите инструкцию, которую сможете повторно использовать в чате или генераторе.")
        form.widgets["text"].setPlaceholderText(
            "Например, портрет по плечи, анфас, мягкий свет. Сохрани веснушки, каре и синюю форму.")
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
    def __init__(self, parent, store, active, before_save, *, fixed_project=False):
        super().__init__(parent)
        self.store = store
        self.before_save = before_save
        self.fixed_project = fixed_project
        self.result_card = None
        self.fields = {}
        self.sources = []
        self.setWindowTitle("Создать персонажа")
        self.resize(800, 635)
        box = QVBoxLayout(self)
        box.addWidget(label("Персонаж для видеопроекта", "section"))
        box.addWidget(label("В паспорте обязательно только имя. Остальные поля, референсы и промты можно добавить позже.",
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
        self.character_count = label("", "muted")
        project_row.addRow(self.character_count)
        self.load_projects(active)
        self.project.setEnabled(not fixed_project)
        self.project.currentIndexChanged.connect(self.update_project_fields)
        box.addLayout(project_row)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.create_passport(), "1. Паспорт")
        self.tabs.addTab(self.create_references(), "2. Референсы")
        self.prompts = CharacterPrompts()
        self.prompts.changed.connect(lambda rows: self.tabs.setTabText(2, f"3. Промты · {len(rows)}"))
        self.tabs.addTab(self.prompts, "3. Промты")
        for index, tip in enumerate((
                "Имя и постоянные детали героя. Только имя обязательно.",
                "Изображения героя, которые помогают показать его лицо и костюм.",
                "Сохраняемые инструкции для отдельных кадров и вариантов образа.")):
            self.tabs.setTabToolTip(index, tip)
        box.addWidget(self.tabs, 1)
        self.status = label("", "muted")
        self.status.hide()
        box.addWidget(self.status)
        actions = QHBoxLayout()
        self.open_card = QCheckBox("Открыть карточку в студии")
        self.open_card.setVisible(not fixed_project)
        actions.addWidget(self.open_card)
        actions.addStretch(1)
        self.close_button = button("Отмена", self.reject)
        actions.addWidget(self.close_button)
        actions.addWidget(button("Сохранить и добавить ещё", lambda: self.save(another=True),
                                 tip="Сохранить карточку и очистить поля, сохранив выбранный проект."))
        actions.addWidget(button("Сохранить персонажа", self.accept, True,
                                 tip="Сохранить текущую карточку и закрыть форму."))
        box.addLayout(actions)
        self.fields["name"].setFocus()

    def load_projects(self, selected):
        projects = self.store.projects()
        rows = [(row["title"], row["id"]) for row in projects]
        if selected is None and rows:
            selected = rows[0][1]
        options = [row for row in rows if row[1] == selected] if self.fixed_project else [
            *rows, ("+ Новый видеопроект", None)]
        choices(self.project, options, selected)
        self.update_project_fields()

    def update_project_fields(self, *_):
        new = self.project.currentData() is None
        self.project_row.setRowVisible(self.project_title, new)
        self.project_row.setRowVisible(self.project_format, new)
        count = 0 if new else len(self.store.project(self.project.currentData())[1]["characters"])
        self.character_count.setText(f"Персонажи в проекте · {count}. Добавляйте столько карточек, сколько нужно.")

    def create_passport(self):
        panel = QWidget()
        form = QFormLayout(panel)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        intro = QHBoxLayout()
        intro.addWidget(label("Опишите детали, которые должны повторяться от кадра к кадру.", "muted"), 1)
        intro.addWidget(button("Заполнить примером", self.fill_example,
                               tip="Подставить данные вымышленного героя только в пустые поля."))
        form.addRow(intro)
        for key, title in CARD_FIELDS["characters"].items():
            if key == "name":
                field = QLineEdit()
                field.setMaxLength(120)
            elif key in {"description", "look"}:
                field = QPlainTextEdit()
                field.setFixedHeight(66)
            else:
                field = QLineEdit()
                field.setMaxLength(1000)
            field.setPlaceholderText("Например, Кира" if key == "name" else PASSPORT_EXAMPLE[key])
            form.addRow("Имя *" if key == "name" else title,
                        describe(field, FIELD_HELP.get(key, f"Опишите параметр «{title}»."), name=title))
            self.fields[key] = field
        self.lock = QCheckBox("Character Lock · использовать референсы в кадрах")
        form.addRow(describe(self.lock, "Когда герой привязан к кадру, передаёт его референсы генератору."))
        return scroll(panel)

    def fill_example(self):
        for key, field in self.fields.items():
            if isinstance(field, QPlainTextEdit):
                if not field.toPlainText().strip():
                    field.setPlainText(PASSPORT_EXAMPLE[key])
            elif not field.text().strip():
                field.setText(PASSPORT_EXAMPLE[key])

    def create_references(self):
        panel = QWidget()
        box = QVBoxLayout(panel)
        box.addWidget(label("Какие изображения подойдут", "section"))
        box.addWidget(label("Портрет анфас показывает лицо. Профиль или три четверти уточняют черты. "
                            "Кадр в полный рост показывает одежду и силуэт. Используйте один образ героя.", "muted"))
        box.addWidget(label(f"До {REFERENCE_LIMIT} файлов PNG, JPG или WebP. Основное изображение станет обложкой. "
                            "Можно добавить свои файлы сейчас или создать референс с ИИ после сохранения.", "muted"))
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
        self.reference_preview.show_file(self.sources[index] if index >= 0 else None, "Начните с портрета анфас")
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
            self.store.save(identifier, revision, state, f"Создан персонаж «{card['name']}»")
        except Exception:
            for name in refs:
                (folder / name).unlink(missing_ok=True)
            raise
        return identifier, card

    def accept(self):
        self.save(another=False)

    def save(self, *, another):
        try:
            self.result_card = self.save_character()
        except (ValueError, OSError) as error:
            self.show_status(str(error))
        except sqlite3.Error:
            self.show_status("Не удалось сохранить персонажа. Проверьте доступ к базе проекта и повторите.")
        else:
            if not another:
                super().accept()
                return
            for field in self.fields.values():
                field.clear()
            self.sources.clear()
            self.refresh_references(0)
            self.prompts.set_rows([], 0)
            self.lock.setChecked(False)
            self.update_project_fields()
            self.close_button.setText("Закрыть")
            self.tabs.setCurrentIndex(0)
            self.fields["name"].setFocus()
            self.show_status(f"Персонаж «{self.result_card[1]['name']}» сохранён. Можно добавить следующего.")
