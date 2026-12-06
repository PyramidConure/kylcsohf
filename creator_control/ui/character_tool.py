"""Create a project character from chat and manage reusable character prompts."""

import sqlite3
from pathlib import Path

from PySide6.QtCore import QSize, QThreadPool, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar, QTabWidget, QVBoxLayout, QWidget,
)

from ..studio import CARD_FIELDS, find_item
from ..studio_images import IMAGE_PROVIDERS, image_key
from ..studio_media import IMAGE_SUFFIXES, complete_card_reference, imported_reference_files, project_folder
from ..studio_store import new_state, uid
from .character_image import CharacterImage, saved_image_choices
from .common import Worker, button, choices, describe, label, scroll, surface, toolbar
from .studio_widgets import FIELD_HELP, Inspector, MediaPreview, choose_reference_files, image_icon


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
    "text": "Создай портрет. Внешность и одежда: [укажите особенности лица, причёску и костюм]. "
            "Камера на уровне глаз, кадр по плечи, нейтральное выражение, мягкий рассеянный свет. "
            "Сохрани черты лица, причёску и одежду. Простой фон без текста.",
}
LOCATION_TEMPLATE = {
    "title": "Общий план локации",
    "text": "Покажи локацию общим планом. Обозначь передний, средний и задний планы. "
            "Сохрани планировку и ориентиры. Уточни время суток, направление света и материалы.",
}
IMAGE_SOURCES_BY_TAB = ("passport", "reference", "prompt")


class CardPrompts(QWidget):
    changed = Signal(list)

    def __init__(self, *, use_in_image=None):
        super().__init__()
        self.rows = []
        self.template = PORTRAIT_TEMPLATE
        box = QVBoxLayout(self)
        intro = QHBoxLayout()
        intro.addWidget(label("Промт описывает кадр. Укажите ракурс, свет и детали, которые нужно сохранить.", "muted"), 1)
        self.template_button = button("Шаблон портрета", lambda: self.edit(new=True, template=self.template),
                                      tip="Открыть готовую инструкцию. Её можно изменить перед сохранением.")
        intro.addWidget(self.template_button)
        box.addLayout(intro)
        row = QHBoxLayout()
        self.list = describe(QListWidget(), "Выберите промт для просмотра и редактирования.", name="Промты карточки")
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
                     tip="Добавить именованную инструкцию для этой карточки.")
        actions = toolbar(add, self.edit_button, self.copy, self.remove)
        self.use_in_image = None
        if use_in_image is not None:
            self.use_in_image = button("В изображение →", use_in_image,
                                       tip="Подставить выбранный промт на вкладку «Изображение».")
            actions.addWidget(self.use_in_image)
        box.addLayout(actions)
        self.update_preview()

    def set_group(self, group):
        location = group == "locations"
        self.template = LOCATION_TEMPLATE if location else PORTRAIT_TEMPLATE
        self.template_button.setText("Шаблон локации" if location else "Шаблон портрета")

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
        if self.use_in_image is not None:
            self.use_in_image.setEnabled(bool(text))

    def set_rows(self, rows, index):
        self.load(rows, index)
        self.changed.emit(self.rows)

    def edit(self, *, new=False, template=None):
        index = self.list.currentRow()
        if not new and index < 0:
            return
        initial = (template or {}) if new else self.rows[index]
        form = Inspector(self, "Новый промт" if new else "Правка промта")
        form.resize(565, 355)
        form.text("title", "Название", initial.get("title", ""), tip=f"Например, «{self.template['title']}».")
        form.text("text", "Промт", initial.get("text", ""), multiline=True,
                  tip="Напишите инструкцию, которую сможете повторно использовать в чате или генераторе.")
        form.widgets["text"].setPlaceholderText(
            "Например, общий план станции в тумане со светом из окон." if self.template is LOCATION_TEMPLATE else
            "Например, портрет по плечи, анфас, мягкий свет. Сохрани веснушки, каре и синюю форму.")
        form.widgets["text"].setFixedHeight(176)
        try:
            while form.exec() == QDialog.DialogCode.Accepted:
                values = form.values()
                if all(values.values()):
                    break
                QMessageBox.warning(form, "Промт", "Заполните название и текст промта.")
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
    def __init__(self, parent, store, active, before_save, *, service, fixed_project=False):
        super().__init__(parent)
        self.store = store
        self.service = service
        self.before_save = before_save
        self.fixed_project = fixed_project
        self.result_card = None
        self.generated_file = None
        self.worker = None
        self.image_form = None
        self.image_context = None
        self.image_subject = None
        self.image_target = None
        self.last_tab = 0
        self.fields = {}
        self.sources = []
        self.setWindowTitle("Создать персонажа")
        self.resize(860, 690)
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
        self.destination = label("", "muted")
        project_row.addRow(self.destination)
        self.character_count = label("", "muted")
        project_row.addRow(self.character_count)
        self.load_projects(active)
        self.project.setEnabled(not fixed_project)
        self.project.currentIndexChanged.connect(self.update_project_fields)
        box.addLayout(project_row)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("characterTabs")
        self.tabs.addTab(self.create_passport(), "1. Паспорт")
        self.tabs.addTab(self.create_references(), "2. Референсы")
        self.prompts = CardPrompts(use_in_image=lambda: self.tabs.setCurrentIndex(3))
        self.prompts.changed.connect(lambda rows: self.tabs.setTabText(2, f"3. Промты · {len(rows)}"))
        self.tabs.addTab(self.prompts, "3. Промты")
        image_page = QWidget()
        self.image_layout = QVBoxLayout(image_page)
        self.image_layout.setContentsMargins(0, 0, 0, 0)
        self.tabs.addTab(image_page, "4. Изображение")
        for index, tip in enumerate((
                "Имя и постоянные детали героя. Только имя обязательно.",
                "Изображения героя, которые помогают показать его лицо и костюм.",
                "Сохраняемые инструкции для отдельных кадров и вариантов образа.",
                "Выбрать источник, настроить генератор и посмотреть результат.")):
            self.tabs.setTabToolTip(index, tip)
        self.tabs.currentChanged.connect(self.open_tab)
        self.update_reference()
        box.addWidget(self.tabs, 1)
        self.status = label("", "muted")
        self.status.hide()
        box.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setAccessibleName("Выполняется запрос на генерацию изображения")
        self.progress.setFixedHeight(8)
        box.addWidget(self.progress)
        self.progress.hide()
        self.saved_panel, saved_layout = surface("studioPanel")
        saved_row = QHBoxLayout()
        self.saved_note = label("")
        saved_row.addWidget(self.saved_note, 1)
        self.open_saved = button("Открыть карточку", self.open_saved_card,
                                 tip="Перейти к последнему сохранённому персонажу в библиотеке его проекта.")
        saved_row.addWidget(self.open_saved)
        self.new_character = button("Следующий персонаж", self.reset_for_next_character,
                                    tip="Вернуться к пустому паспорту нового персонажа.")
        saved_row.addWidget(self.new_character)
        self.new_character.hide()
        saved_layout.addLayout(saved_row)
        box.addWidget(self.saved_panel)
        self.saved_panel.hide()
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.close_button = button("Отмена", self.reject)
        actions.addWidget(self.close_button)
        self.save_more = button("Сохранить и добавить ещё", lambda: self.save(another=True),
                                tip="Сохранить карточку и очистить поля, сохранив выбранный проект.")
        actions.addWidget(self.save_more)
        self.save_open = button("Сохранить и открыть карточку", self.accept, True,
                                tip="Сохранить текущего персонажа и сразу открыть его карточку в библиотеке.")
        actions.addWidget(self.save_open)
        box.addLayout(actions)
        self.project.currentIndexChanged.connect(self.refresh_image_project)
        self.fields["name"].setFocus()

    def open_tab(self, index):
        on_image = index == 3
        self.save_more.setVisible(not on_image)
        self.save_open.setVisible(not on_image)
        if index != 3:
            self.new_character.hide()
            self.last_tab = index
            return
        self.load_image_form(IMAGE_SOURCES_BY_TAB[self.last_tab])

    def refresh_image_project(self, *_):
        if self.tabs.currentIndex() == 3 and not self.worker:
            self.load_image_form(self.image_form.mode if self.image_form else "passport")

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
        project = "Новый проект" if new else f"«{self.project.currentText()}»"
        self.destination.setText(f"Куда сохраняется · ИИ-Киностудия → {project} → 3. Библиотека → Персонажи")
        self.character_count.setText(f"Персонажи в проекте · {count}")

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
        box.addWidget(label("Выберите сразу несколько файлов PNG, JPG или WebP. Основное изображение станет обложкой.",
                            "muted"))
        row = QHBoxLayout()
        self.references = QListWidget()
        self.references.setAccessibleName("Изображения персонажа")
        self.references.setIconSize(QSize(62, 44))
        self.references.currentRowChanged.connect(self.update_reference)
        self.reference_preview = MediaPreview()
        self.preview_caption = label("", "muted")
        preview = QVBoxLayout()
        preview.setContentsMargins(0, 0, 0, 0)
        preview.addWidget(self.preview_caption)
        preview.addWidget(self.reference_preview, 1)
        row.addWidget(self.references, 2)
        row.addLayout(preview, 3)
        box.addLayout(row, 1)
        self.add_files = button("+ Изображения", self.choose_references, True,
                                tip="Можно выбрать сразу несколько изображений, например анфас, профиль и полный рост.")
        self.primary = button("Сделать основным", self.make_primary, tip="Поднять выбранное изображение на первое место.")
        self.remove = button("Убрать", self.remove_reference, tip="Исключить выбранный файл из новой карточки.")
        box.addLayout(toolbar(self.add_files, self.primary, self.remove))
        return panel

    def choose_references(self):
        files = choose_reference_files(self)
        if not files:
            return
        before = len(self.sources)
        skipped = self.add_references(files)
        note = f"Добавлено: {len(self.sources) - before} · Всего в карточке: {len(self.sources)}"
        if skipped:
            note += f" · Не удалось прочитать: {skipped}"
        self.show_status(note)
        if self.tabs.currentIndex() == 3:
            self.load_image_form("reference")

    def add_references(self, files):
        skipped = 0
        for source in map(Path, files):
            if source in self.sources:
                continue
            if source.suffix.lower() not in IMAGE_SUFFIXES or image_icon(source).isNull():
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
        generated = index < 0 and self.generated_file is not None
        self.preview_caption.setVisible(generated)
        if generated:
            self.preview_caption.setText(f"Сохранённое изображение · «{self.result_card[1]['name']}»")
        selected = self.sources[index] if index >= 0 else self.generated_file
        self.reference_preview.show_file(selected, "Начните с портрета анфас")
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

    def passport_values(self):
        return {key: (field.toPlainText() if isinstance(field, QPlainTextEdit) else field.text()).strip()
                for key, field in self.fields.items()}

    def named_passport(self):
        values = self.passport_values()
        if not values["name"]:
            self.tabs.setCurrentIndex(0)
            self.fields["name"].setFocus()
            raise ValueError("Введите имя персонажа.")
        return values

    def save_character(self):
        values = self.named_passport()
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
        folder = project_folder(self.store.db, identifier) if self.sources else None
        for path in self.sources:
            if image_icon(path).isNull():
                raise ValueError(f"Файл «{path.name}» больше нельзя прочитать. Проверьте референсы.")
        with imported_reference_files(folder, self.sources) as refs:
            card = values | {"id": uid(), "locked": self.lock.isChecked(), "prompts": self.prompts.rows,
                             "reference": refs[0] if refs else "", "references": refs,
                             "reference_labels": {name: path.name for name, path in zip(refs, self.sources)}}
            state["characters"].append(card)
            self.store.save(identifier, revision, state, f"Создан персонаж «{card['name']}»")
        return identifier, card

    def accept(self):
        self.save(another=False)

    def open_saved_card(self):
        if self.worker or not self.result_card:
            return
        draft = (any(self.passport_values().values()) or self.sources or self.prompts.rows or self.lock.isChecked()
                 or (self.project.currentData() is None and self.project_title.text().strip()))
        if draft and QMessageBox.question(
                self, "Открыть сохранённую карточку",
                "Открыть предыдущего персонажа и закрыть текущий черновик без сохранения?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        super().accept()

    def save(self, *, another):
        if self.worker:
            return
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
            self.reset_for_next_character()

    def reset_for_next_character(self, *, stay_on_image=False):
        for field in self.fields.values():
            field.clear()
        self.generated_file = None
        self.image_context = None
        self.image_target = None
        self.sources.clear()
        self.refresh_references(0)
        self.prompts.set_rows([], 0)
        self.lock.setChecked(False)
        self.update_project_fields()
        self.close_button.setText("Закрыть")
        if not stay_on_image:
            self.tabs.setCurrentIndex(0)
            self.fields["name"].setFocus()
        self.show_status("")
        self.saved_note.setText(f"Сохранён «{self.result_card[1]['name']}» · "
                                f"«{self.project.currentText()}» → 3. Библиотека → Персонажи")
        self.saved_panel.show()
        self.new_character.hide()

    def load_image_form(self, source, *, reset=False):
        try:
            passport = self.passport_values()
            project = self.project.currentData()
            saved_card = None
            if self.image_target and not (any(passport.values()) or self.sources or self.prompts.rows or
                                          self.lock.isChecked()) and project == self.image_target[0]:
                project, identifier = self.image_target
                revision, state = self.store.project(project)
                saved_card = find_item(state["characters"], identifier)
                context = (project, revision, identifier)
                card = saved_card
                references = saved_image_choices(project_folder(self.store.db, project), card)
                selected = self.generated_file.name if self.generated_file else None
                saved_prompt = ""
            else:
                if project is None:
                    revision = self.project_title.text().strip()
                    state = new_state(revision or "Новый проект",
                                      {"формат и длительность": self.project_format.currentData()}, "1080p")
                else:
                    revision, state = self.store.project(project)
                card = passport | {"prompts": self.prompts.rows}
                references = [(i, f"Основной · {path.name}" if i == 0 else path.name, path)
                              for i, path in enumerate(self.sources)]
                selected = self.references.currentRow()
                saved_prompt = self.prompts.selected_text()
                context = (project, revision, card, references, selected, saved_prompt)
            self.new_character.setVisible(saved_card is not None)
            subject = project, saved_card["id"] if saved_card else None
            if not reset and self.image_context is not None and subject == self.image_subject:
                if context != self.image_context:
                    self.image_form.refresh_inputs(state, card, references, selected, saved_prompt)
                    self.image_context = context
                self.image_form.switch_source(source)
                return
            form = CharacterImage(self, self.store.db, state, card, references, source=source,
                                  immediate="saved" if saved_card else "new", vault=self.service.vault,
                                  selected_reference=selected, saved_prompt=saved_prompt,
                                  add_files=None if saved_card else self.choose_references)
        except (ValueError, OSError, sqlite3.Error) as error:
            self.show_status(str(error))
            return
        if self.image_form:
            self.image_layout.removeWidget(self.image_form)
            self.image_form.hide()
            self.image_form.deleteLater()
        self.image_form = form
        self.image_context = context
        self.image_subject = subject
        self.image_layout.addWidget(form)
        form.submitted.connect(lambda request: self.start_generation(request, project=project, card=saved_card))
        if form.character_name is not None:
            form.character_name.textEdited.connect(self.fields["name"].setText)
        if saved_card and self.generated_file:
            form.output.show_file(self.generated_file, "Изображение сохранено в карточке")

    def start_generation(self, request, *, project, card=None):
        if self.worker:
            return
        try:
            if project is None and not self.project_title.text().strip():
                self.project_title.setFocus()
                raise ValueError("Введите название нового проекта.")
            image_key(self.service.vault, request["provider"])
            self.store.db.settings({"studio_image_provider": request["provider"]})
            if card is None:
                self.fields["name"].setText(request.pop("character_name"))
                self.result_card = self.save_character()
                project, card = self.result_card
                if request["source"] == "reference":
                    request["reference_files"] = [card["references"][index] for index in request["reference_files"]]
                self.reset_for_next_character(stay_on_image=True)
                self.image_target = (project, card["id"])
                self.new_character.show()
            self.queue_generation(project, card, request)
        except (ValueError, OSError) as error:
            self.show_status(str(error))
        except sqlite3.Error:
            self.show_status("Не удалось подготовить запрос. Проверьте проект и очередь.")

    def queue_generation(self, project, card, request):
        payload = request | {"character": card["id"]}
        job_id, = self.store.enqueue(project, [("character_reference", payload)])
        job = self.store.claim(project, [job_id])
        if job is None:
            self.load_image_form(self.image_form.mode, reset=True)
            self.show_status("Запрос сохранён. Его можно запустить в разделе «5. Очередь и версии».")
            return
        self.show_status(f"Генерирую «{card['name']}» через {IMAGE_PROVIDERS[request['provider']]}…")
        self.worker = Worker("Референс персонажа", lambda: complete_card_reference(self.store, self.service, job))
        self.worker.signals.completed.connect(self.generation_done)
        self.worker.signals.error.connect(self.generation_failed)
        self.update_generation_controls()
        QThreadPool.globalInstance().start(self.worker)

    def update_generation_controls(self):
        ready = self.worker is None
        self.progress.setVisible(not ready)
        for widget in (self.project_title, self.project_format, self.tabs, self.saved_panel,
                       self.save_more, self.save_open, self.close_button):
            widget.setEnabled(ready)
        self.project.setEnabled(ready and not self.fixed_project)

    @Slot(object)
    def generation_done(self, path):
        self.worker = None
        self.generated_file = path
        self.load_image_form("reference", reset=True)
        self.update_generation_controls()
        self.update_reference()
        self.show_status("Изображение сохранено в референсах карточки. Можно открыть её или добавить следующего персонажа.")

    @Slot(str)
    def generation_failed(self, reason):
        self.worker = None
        if self.image_target and self.image_form:
            self.load_image_form(self.image_form.mode, reset=True)
        self.update_generation_controls()
        self.show_status(f"{reason} Карточка сохранена. Запрос можно повторить в «5. Очередь и версии».")

    def reject(self):
        if not self.worker:
            super().reject()

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
        else:
            super().closeEvent(event)
