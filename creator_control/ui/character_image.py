"""Choose exactly which character data will be sent for image generation."""

from PySide6.QtCore import QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QSizePolicy,
    QVBoxLayout, QWidget,
)

from ..studio import CARD_FIELDS, CHARACTER_IMAGE_SOURCES, character_reference_prompt, reference_files
from ..studio_images import IMAGE_KEY_LABELS, IMAGE_KEY_NAMES, validate_api_key
from ..studio_media import media_path
from .common import button, choices, describe, label, scroll, surface
from .studio_widgets import MediaPreview, image_icon, image_service_fields


SOURCE_HELP = {
    "passport": "Берёт внешность и костюм из паспорта. Можно добавить задачу из сохранённого промта.",
    "reference": "Отправляет выбранное изображение и ваши правки. Результат сохранится как новый вариант.",
    "prompt": "Берёт задачу из выбранного промта. При желании добавьте внешность из паспорта.",
}
EDIT_EXAMPLE = "Замени синий плащ на красный и добавь мягкий боковой свет."
KEY_PAGES = {"openai": "https://platform.openai.com/api-keys", "gemini": "https://aistudio.google.com/apikey"}


def saved_image_choices(folder, card):
    rows = []
    for index, name in enumerate(reference_files(card), 1):
        try:
            path = media_path(folder, name)
        except ValueError:
            continue
        rows.append((name, "Основной референс" if index == 1 else f"Референс {index}", path))
    return rows


class CharacterImage(QWidget):
    submitted = Signal(dict)

    def __init__(self, parent, db, state, card, references, *, source, selected_reference=None,
                 saved_prompt="", immediate=False, vault):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        workspace = QWidget()
        columns = QHBoxLayout(workspace)
        columns.setContentsMargins(10, 10, 10, 10)
        sources = QWidget()
        self.form = QFormLayout(sources)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        columns.addWidget(sources, 3)
        sidebar, aside = surface("studioPanel")
        sidebar.setMinimumWidth(243)
        columns.addWidget(sidebar, 2)
        layout.addWidget(scroll(workspace), 1)
        self.mode = None
        self.vault = vault
        self.needs_key = bool(immediate)
        self.key_configured = False
        self.manual_text = {}
        self.assembled = ""
        self.assembled_from = ""
        self.preferred_prompt = None
        source_picker = QWidget()
        source_picker.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        source_row = QHBoxLayout(source_picker)
        source_row.setContentsMargins(0, 0, 0, 0)
        group = QButtonGroup(self)
        self.source_buttons = {}
        for key, title in CHARACTER_IMAGE_SOURCES.items():
            action = button(title, lambda _checked, mode=key: self.switch_source(mode), tip=SOURCE_HELP[key])
            action.setCheckable(True)
            action.setObjectName("libraryCategory")
            group.addButton(action)
            source_row.addWidget(action, 1)
            self.source_buttons[key] = action
        self.form.addRow(label("Источник изображения", "section"))
        self.form.addRow(source_picker)
        self.hint = label("", "muted")
        self.form.addRow(self.hint)
        self.character_name = QLineEdit(card["name"]) if immediate == "new" else None
        if self.character_name is not None:
            self.character_name.setMaxLength(120)
            self.character_name.setPlaceholderText("Имя для новой карточки")
            self.form.addRow("Имя", describe(self.character_name, "Имя для сохранения карточки.", name="Имя персонажа"))

        self.reference = QComboBox()
        self.form.addRow("Референс", describe(self.reference, "Выберите изображение для правки.", name="Входное изображение"))
        self.preview = MediaPreview()
        self.preview.setFixedHeight(88)
        describe(self.preview, "Именно это изображение будет передано генератору.", name="Входное изображение")
        self.form.addRow(self.preview)
        self.changes = QLineEdit()
        self.changes.setMaxLength(2000)
        self.changes.setPlaceholderText(EDIT_EXAMPLE)
        self.form.addRow("Что изменить", describe(self.changes, "Опишите правки к изображению одной строкой.",
                                                  name="Что изменить"))

        self.saved = QComboBox()
        self.form.addRow("Промт", describe(self.saved, "Выберите сохранённый промт карточки.", name="Сохранённый промт"))
        self.add_prompt = QCheckBox("Добавить сохранённый промт")
        self.add_prompt.setChecked(True)
        self.form.addRow(self.add_prompt)
        self.add_passport = QCheckBox("Добавить внешность из паспорта")
        self.add_passport.setChecked(True)
        self.form.addRow(self.add_passport)
        self.custom_task = QPlainTextEdit()
        self.custom_task.setFixedHeight(64)
        self.custom_task.setPlaceholderText("Например, поясной портрет на фоне ночного вокзала.")
        self.form.addRow("Задача", describe(self.custom_task, "Ваша инструкция для генератора.", name="Задача изображения"))

        self.editor = QPlainTextEdit()
        self.editor.setMinimumHeight(155)
        request_header = QHBoxLayout()
        request_header.addWidget(label("Текст запроса", "section"), 1)
        self.rebuild = button("Собрать заново", self.restore_request,
                              tip="Заменить ручной текст текущими данными паспорта и промта.")
        request_header.addWidget(self.rebuild)
        self.form.addRow(request_header)
        self.request_origin = label("", "muted")
        self.form.addRow(self.request_origin)
        self.form.addRow(describe(self.editor, "Проверьте итоговый текст перед отправкой.", name="Текст запроса"))
        aside.addWidget(label("Настройки генерации", "section"))
        if immediate == "saved":
            aside.addWidget(label(f"Персонаж «{card['name']}»", "muted"))
        settings = QFormLayout()
        settings.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.providers, self.resolution = image_service_fields(settings, db, state.get("resolution", "HD"))
        aside.addLayout(settings)
        self.connection = label("", "muted")
        aside.addWidget(self.connection)
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        key_box = QWidget()
        keys = QVBoxLayout(key_box)
        keys.setContentsMargins(0, 0, 0, 0)
        keys.addWidget(describe(self.key_input, "Вставьте ключ выбранного сервиса.", name="API-ключ"))
        self.save_key = button("Сохранить ключ", self.save_provider_key, tip="Сохранить ключ в Windows Credential Manager.")
        key_actions = QHBoxLayout()
        key_actions.addWidget(self.save_key)
        key_actions.addWidget(button("Где получить", self.open_key_page, tip="Открыть страницу API-ключей сервиса."))
        keys.addLayout(key_actions)
        self.key_box = key_box
        aside.addWidget(self.key_box)
        self.output = MediaPreview()
        self.output.setMinimumHeight(105)
        self.output.setAccessibleName("Результат генерации")
        if immediate:
            aside.addWidget(label("Результат", "section"))
            aside.addWidget(self.output, 1)
            self.output.show_file(None, "Здесь появится изображение")
        else:
            self.output.hide()
            aside.addStretch(1)
        action = {"new": "Сохранить и генерировать", "saved": "Генерировать вариант"}.get(immediate, "Добавить в очередь")
        self.save_button = button(action, self.submit, True, tip="Подтвердить текущий источник и параметры.")
        self.requirement = label("", "muted")
        footer = QHBoxLayout()
        footer.setContentsMargins(10, 4, 10, 4)
        footer.addWidget(self.requirement, 1)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)

        self.reference.currentIndexChanged.connect(self.render_source)
        self.changes.textChanged.connect(self.render_source)
        self.saved.currentIndexChanged.connect(self.render_source)
        self.add_passport.toggled.connect(self.render_source)
        self.add_prompt.toggled.connect(self.render_source)
        self.custom_task.textChanged.connect(self.render_source)
        if self.character_name is not None:
            self.character_name.textChanged.connect(self.render_source)
        self.editor.textChanged.connect(self.record_edit)
        self.providers.currentIndexChanged.connect(self.refresh_connection)
        self.key_input.textChanged.connect(lambda value: self.save_key.setEnabled(bool(value.strip())))
        self.refresh_inputs(state, card, references, selected_reference, saved_prompt)
        self.switch_source(source)
        self.refresh_connection()

    def refresh_inputs(self, state, card, references, selected_reference, saved_prompt):
        self.state, self.card = state, card
        self.has_passport = any(card.get(key) for key in CARD_FIELDS["characters"] if key not in {"name", "voice"})
        self.reference_paths = {key: path for key, _title, path in references}
        with QSignalBlocker(self.reference):
            self.reference.clear()
            for key, title, path in references:
                self.reference.addItem(image_icon(path, 72), title, key)
            if selected_reference in self.reference_paths:
                self.reference.setCurrentIndex(self.reference.findData(selected_reference))

        entries = [(entry["title"], entry["text"]) for entry in card.get("prompts", []) if entry["text"].strip()]
        selected = self.saved.currentData()
        if self.preferred_prompt != saved_prompt or (selected and all(text != selected for _, text in entries)):
            selected = saved_prompt or (entries[0][1] if entries else None)
        self.preferred_prompt = saved_prompt
        with QSignalBlocker(self.saved):
            choices(self.saved, entries, selected or "", first="Свой текст")
        if self.character_name is not None:
            with QSignalBlocker(self.character_name):
                self.character_name.setText(card["name"])
        if self.mode is not None:
            self.render_source()

    def switch_source(self, mode):
        self.mode = mode
        self.source_buttons[mode].setChecked(True)
        self.render_source()

    def render_source(self, *_):
        mode = self.mode
        from_image = mode == "reference"
        missing_passport = mode == "passport" and not self.has_passport
        has_prompts = self.saved.count() > 1
        use_saved = mode == "prompt" or (mode == "passport" and has_prompts and self.add_prompt.isChecked())
        help_text = SOURCE_HELP[mode]
        if missing_passport:
            help_text = "Вернитесь в паспорт и опишите внешность или выберите «По промту»."
        elif from_image and not self.reference_paths:
            help_text = "Вернитесь в «Референсы» и нажмите «+ Изображения», чтобы выбрать исходник."
        self.hint.setText(help_text)
        for widget in (self.reference, self.preview, self.changes):
            self.form.setRowVisible(widget, from_image)
        self.form.setRowVisible(self.add_prompt, mode == "passport" and has_prompts)
        self.form.setRowVisible(self.add_passport, mode == "prompt" and self.has_passport)
        self.form.setRowVisible(self.saved, use_saved and has_prompts)
        self.form.setRowVisible(self.custom_task, use_saved and self.saved.currentData() is None)
        self.editor.setReadOnly(from_image or missing_passport)
        self.editor.setPlaceholderText("Здесь появится текст запроса.")
        if from_image:
            self.preview.show_file(self.reference_paths.get(self.reference.currentData()), "Добавьте изображение в «Референсы»")
        self.assembled, self.assembled_from = self.compose_request(use_saved)
        with QSignalBlocker(self.editor):
            self.editor.setPlainText(self.manual_text.get(mode, self.assembled))
        self.update_validation()

    def compose_request(self, use_saved):
        if self.mode == "reference":
            changes = self.changes.text().strip()
            return (f"Измени изображение по этой инструкции: {changes}\n"
                    "Сохрани внешность персонажа и остальные детали исходного изображения, если их изменение не запрошено."
                    if changes else ""), "Референс и описание правок"
        saved = self.saved.currentData() if use_saved else None
        task = (saved or self.custom_task.toPlainText()).strip() if use_saved else ""
        task_origin = f"промт «{self.saved.currentText()}»" if saved else "своя задача"
        if self.mode == "prompt" and not task:
            return "", ""
        if self.has_passport and (self.mode == "passport" or self.add_passport.isChecked()):
            name = self.character_name.text().strip() if self.character_name is not None else self.card["name"]
            origin = f"Паспорт и {task_origin}" if task else "Паспорт"
            return character_reference_prompt(self.state, self.card | {"name": name or "Новый персонаж"}, task), origin
        return task, task_origin

    def record_edit(self):
        text = self.editor.toPlainText()
        if text == self.assembled:
            self.manual_text.pop(self.mode, None)
        else:
            self.manual_text[self.mode] = text
        self.update_validation()

    def restore_request(self):
        self.manual_text.pop(self.mode, None)
        self.render_source()

    def request_ready(self):
        ready = bool(self.editor.toPlainText().strip())
        if self.character_name is not None:
            ready = ready and bool(self.character_name.text().strip())
        if self.mode == "reference":
            ready = ready and self.reference.currentIndex() >= 0
        return ready

    def update_validation(self, *_):
        manual = self.mode in self.manual_text
        self.request_origin.setText("Ручная версия · «Собрать заново» применит данные карточки."
                                    if manual else f"В запросе · {self.assembled_from}")
        self.request_origin.setVisible(manual or bool(self.assembled))
        self.rebuild.setVisible(manual)
        instruction = "Запрос использует баланс выбранного сервиса."
        if self.character_name is not None and not self.character_name.text().strip():
            instruction = "Введите имя персонажа."
        elif self.mode == "reference" and self.reference.currentIndex() < 0:
            instruction = "Добавьте исходное изображение."
        elif not self.editor.toPlainText().strip():
            instruction = "Подготовьте текст запроса."
        elif self.needs_key and not self.key_configured:
            instruction = "Сохраните API-ключ, чтобы запустить запрос."
        self.requirement.setText(instruction)
        self.save_button.setEnabled(self.request_ready() and (self.key_configured or not self.needs_key))

    def refresh_connection(self, *_):
        provider = self.providers.currentData()
        service = IMAGE_KEY_LABELS[provider]
        self.key_input.clear()
        self.key_input.setPlaceholderText(f"Вставьте {service} API-ключ")
        self.save_key.setEnabled(False)
        self.key_configured = False
        try:
            self.key_configured = bool(self.vault.get(IMAGE_KEY_NAMES[provider]))
        except (ValueError, OSError):
            self.connection.setText("Не удалось прочитать ключ из Windows Credential Manager.")
        else:
            if self.key_configured:
                status = "ключ сохранён. Доступ проверится при запуске."
            elif self.needs_key:
                status = "добавьте API-ключ для запуска."
            else:
                status = "для запуска задачи понадобится API-ключ."
            self.connection.setText(f"{service} · {status}")
        self.key_box.setVisible(not self.key_configured)
        self.update_validation()

    def save_provider_key(self):
        provider = self.providers.currentData()
        key = self.key_input.text().strip()
        try:
            validate_api_key(IMAGE_KEY_LABELS[provider], key)
            self.vault.put(IMAGE_KEY_NAMES[provider], key)
        except (ValueError, OSError) as error:
            self.connection.setText(str(error))
        else:
            self.refresh_connection()

    def open_key_page(self):
        QDesktopServices.openUrl(QUrl(KEY_PAGES[self.providers.currentData()]))

    def request(self):
        if not self.request_ready():
            return None
        data = {"source": self.mode, "provider": self.providers.currentData(), "resolution": self.resolution.currentData(),
                "prompt": self.editor.toPlainText().strip(),
                "reference_file": self.reference.currentData() if self.mode == "reference" else None}
        if self.character_name is not None:
            data["character_name"] = self.character_name.text().strip()
        return data

    def submit(self):
        self.update_validation()
        if self.save_button.isEnabled():
            self.submitted.emit(self.request())


def character_image_request(parent, db, state, card, references, **options):
    dialog = QDialog(parent)
    dialog.setWindowTitle(f"Изображение · {card['name']}")
    dialog.resize(810, 630)
    layout = QVBoxLayout(dialog)
    form = CharacterImage(dialog, db, state, card, references, **options)
    layout.addWidget(form)
    close = button("Отмена", dialog.reject, tip="Закрыть окно генерации.")
    layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
    form.submitted.connect(dialog.accept)
    try:
        return form.request() if dialog.exec() == QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()
