"""Choose exactly which character data will be sent for image generation."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLineEdit, QSizePolicy, QWidget

from ..studio import CARD_FIELDS, CHARACTER_IMAGE_SOURCES, character_reference_prompt, reference_files
from ..studio_media import media_path
from .common import button, choices, describe, label
from .studio_widgets import Inspector, MediaPreview, image_icon, image_service_fields


SOURCE_HELP = {
    "passport": "Собирает описание внешности и визуальный стиль проекта. Запрос отправляется без изображения.",
    "reference": "Отправляет выбранное изображение и ваши правки. Результат сохранится как новый вариант.",
    "prompt": "Отправляет только текст ниже. Выберите сохранённый промт или напишите свой.",
}
EDIT_EXAMPLE = "Замени синий плащ на красный и добавь мягкий боковой свет."


def saved_image_choices(folder, card):
    rows = []
    for index, name in enumerate(reference_files(card), 1):
        try:
            path = media_path(folder, name)
        except ValueError:
            continue
        rows.append((name, "Основной референс" if index == 1 else f"Референс {index}", path))
    return rows


class CharacterImage(Inspector):
    def __init__(self, parent, db, state, card, references, *, source, selected_reference=None,
                 saved_prompt="", immediate=False):
        action = {"new": "Сохранить и генерировать", "saved": "Генерировать"}.get(immediate, "Добавить в очередь")
        super().__init__(parent, f"Изображение · {card['name']}", save_text=action)
        self.resize(760, 665)
        self.form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        self.mode = None
        self.has_passport = any(card.get(key) for key in CARD_FIELDS["characters"] if key not in {"name", "voice"})
        self.drafts = {"passport": character_reference_prompt(state, card) if self.has_passport else "",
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

        self.reference = QComboBox()
        for key, title, path in references:
            self.reference.addItem(image_icon(path, 72), title, key)
        if selected_reference in self.reference_paths:
            self.reference.setCurrentIndex(self.reference.findData(selected_reference))
        self.field("Входное изображение", self.reference, "Выберите конкретный референс для изменения.")
        self.preview = MediaPreview()
        self.preview.setFixedHeight(112)
        describe(self.preview, "Именно это изображение будет передано генератору.", name="Входное изображение")
        self.form.addRow(self.preview)
        self.changes = QLineEdit()
        self.changes.setMaxLength(2000)
        self.changes.setPlaceholderText(EDIT_EXAMPLE)
        self.field("Что изменить", self.changes, "Опишите правки к изображению одной строкой. "
                   "Например, поменяйте одежду, фон, выражение лица или ракурс.")

        self.saved = QComboBox()
        choices(self.saved, ((entry["title"], entry["text"]) for entry in card.get("prompts", [])), saved_prompt,
                first="Свой текст")
        self.field("Сохранённый промт", self.saved, "Выберите промт карточки и при необходимости отредактируйте его.")
        self.providers, self.resolution = image_service_fields(self, db, state.get("resolution", "HD"))
        self.text("prompt", "Текст запроса", multiline=True,
                  tip="Проверьте итоговый текст, который получит генератор.")
        self.editor = self.widgets["prompt"]
        self.editor.setMaximumHeight(480)
        self.editor.setMinimumHeight(150)
        note = ("Карточка сохранится до отправки запроса. " if immediate == "new" else "")
        self.form.addRow(label(note + "Генерация расходует баланс выбранного сервиса.", "muted"))

        self.reference.currentIndexChanged.connect(self.update_reference)
        self.changes.textChanged.connect(self.update_reference)
        self.saved.activated.connect(lambda: self.editor.setPlainText(self.saved.currentData() or ""))
        self.editor.textChanged.connect(self.update_validation)
        self.switch_source(source)

    def switch_source(self, mode):
        if self.mode in self.drafts:
            self.drafts[self.mode] = self.editor.toPlainText()
        self.mode = mode
        self.source_buttons[mode].setChecked(True)
        from_image = mode == "reference"
        missing_passport = mode == "passport" and not self.has_passport
        self.hint.setText("Добавьте описание внешности в паспорт или выберите другой источник."
                          if missing_passport else SOURCE_HELP[mode])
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

    def update_validation(self):
        ready = bool(self.editor.toPlainText().strip())
        if self.mode == "reference":
            ready = ready and self.reference.currentIndex() >= 0
        self.save_button.setEnabled(ready)

    def request(self):
        self.update_validation()
        if not self.save_button.isEnabled():
            return None
        return {"source": self.mode, "provider": self.providers.currentData(), "resolution": self.resolution.currentData(),
                "prompt": self.editor.toPlainText().strip(),
                "reference_file": self.reference.currentData() if self.mode == "reference" else None}

    def accept(self):
        if self.request() is not None:
            super().accept()


def character_image_request(parent, db, state, card, references, **options):
    form = CharacterImage(parent, db, state, card, references, **options)
    try:
        return form.request() if form.exec() == QDialog.DialogCode.Accepted else None
    finally:
        form.deleteLater()
