"""Choose exactly which character data will be sent for image generation."""

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QSizePolicy,
    QVBoxLayout, QWidget,
)

from ..studio import CARD_FIELDS, CHARACTER_IMAGE_SOURCES, character_reference_prompt, reference_files
from ..studio_images import IMAGE_KEY_LABELS, IMAGE_KEY_NAMES, validate_api_key
from ..studio_media import media_path
from .common import button, choices, describe, label, scroll, surface
from .studio_widgets import MediaPreview, image_icon, image_service_fields


SOURCE_HELP = {
    "passport": "Собирает описание внешности и визуальный стиль проекта. Запрос отправляется без изображения.",
    "reference": "Отправляет выбранное изображение и ваши правки. Результат сохранится как новый вариант.",
    "prompt": "Отправляет только текст ниже. Выберите сохранённый промт или напишите свой.",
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
        self.has_passport = any(card.get(key) for key in CARD_FIELDS["characters"] if key not in {"name", "voice"})
        self.drafts = {"passport": character_reference_prompt(state, card | {"name": card["name"] or "Новый персонаж"})
                       if self.has_passport else "",
                       "prompt": saved_prompt}
        self.reference_paths = {key: path for key, _title, path in references}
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
            self.character_name.textChanged.connect(self.update_validation)

        self.reference = QComboBox()
        for key, title, path in references:
            self.reference.addItem(image_icon(path, 72), title, key)
        if selected_reference in self.reference_paths:
            self.reference.setCurrentIndex(self.reference.findData(selected_reference))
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
        choices(self.saved, ((entry["title"], entry["text"]) for entry in card.get("prompts", [])), saved_prompt,
                first="Свой текст")
        self.form.addRow("Промт", describe(self.saved, "Выберите сохранённый промт карточки.", name="Сохранённый промт"))
        self.editor = QPlainTextEdit()
        self.editor.setMinimumHeight(155)
        self.form.addRow(label("Текст запроса", "section"))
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

        self.reference.currentIndexChanged.connect(self.update_reference)
        self.changes.textChanged.connect(self.update_reference)
        self.saved.activated.connect(lambda: self.editor.setPlainText(self.saved.currentData() or ""))
        self.editor.textChanged.connect(self.update_validation)
        self.providers.currentIndexChanged.connect(self.refresh_connection)
        self.key_input.textChanged.connect(lambda value: self.save_key.setEnabled(bool(value.strip())))
        self.switch_source(source)
        self.refresh_connection()

    def switch_source(self, mode):
        if self.mode in self.drafts:
            self.drafts[self.mode] = self.editor.toPlainText()
        self.mode = mode
        self.source_buttons[mode].setChecked(True)
        from_image = mode == "reference"
        missing_passport = mode == "passport" and not self.has_passport
        help_text = SOURCE_HELP[mode]
        if missing_passport:
            help_text = "Вернитесь в паспорт и опишите внешность или выберите «По промту»."
        elif from_image and not self.reference_paths:
            help_text = "Вернитесь в «Референсы» и нажмите «+ Изображения», чтобы выбрать исходник."
        self.hint.setText(help_text)
        for widget in (self.reference, self.preview, self.changes):
            self.form.setRowVisible(widget, from_image)
        self.form.setRowVisible(self.saved, mode == "prompt" and self.saved.count() > 1)
        self.editor.setReadOnly(from_image or missing_passport)
        self.editor.setPlaceholderText(
            "Опишите героя, ракурс и свет. Например, портрет по плечи с тёплым боковым светом."
            if mode == "prompt" else "")
        if from_image:
            self.update_reference()
        else:
            self.editor.setPlainText(self.drafts[mode])
        self.update_validation()

    def update_reference(self, *_):
        if self.mode != "reference":
            return
        self.preview.show_file(self.reference_paths.get(self.reference.currentData()), "Добавьте изображение в «Референсы»")
        changes = self.changes.text().strip()
        text = (f"Измени изображение по этой инструкции: {changes}\n"
                "Сохрани внешность персонажа и остальные детали исходного изображения, если их изменение не запрошено.")
        self.editor.setPlainText(text if changes else "")
        self.update_validation()

    def request_ready(self):
        ready = bool(self.editor.toPlainText().strip())
        if self.character_name is not None:
            ready = ready and bool(self.character_name.text().strip())
        if self.mode == "reference":
            ready = ready and self.reference.currentIndex() >= 0
        return ready

    def update_validation(self, *_):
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
