"""Choose exactly which character data will be sent for image generation."""

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget,
)

from ..studio import CARD_FIELDS, CHARACTER_IMAGE_SOURCES, character_reference_prompt, location_reference_prompt, reference_files
from ..studio_images import (IMAGE_KEY_LABELS, IMAGE_KEY_NAMES, IMAGE_REFERENCE_LIMITS, validate_api_key,
                            validate_image_references)
from ..studio_media import media_path
from .common import button, choices, describe, label, scroll, surface
from .studio_widgets import MediaPreview, image_icon, image_service_fields


SOURCE_HELP = {
    "passport": "Берёт внешность и костюм из паспорта. Можно добавить задачу из сохранённого промта.",
    "reference": "Отметьте файлы и назначьте роли. Все отмеченные изображения попадут в один запрос.",
    "prompt": "Берёт задачу из выбранного промта. При желании добавьте внешность из паспорта.",
}
KEY_PAGES = {"openai": "https://platform.openai.com/api-keys", "gemini": "https://aistudio.google.com/apikey"}
REFERENCE_ID = Qt.ItemDataRole.UserRole
REFERENCE_ROLES = {
    "general": ("Общий референс", "ориентир для дополнительных деталей"),
    "base": ("Основа кадра", "основная композиция и расположение героя"),
    "appearance": ("Внешность", "черты лица, причёска и пропорции героя"),
    "wardrobe": ("Костюм", "одежда, цвета, материалы и аксессуары"),
    "pose": ("Поза и ракурс", "положение тела, направление взгляда и точка съёмки"),
    "background": ("Фон", "локация, окружение и детали заднего плана"),
    "style": ("Свет и стиль", "свет, палитра и художественная обработка"),
}
LOCATION_ROLES = {
    "general": ("Общий референс", "ориентир для деталей"),
    "base": ("Основа кадра", "планировка, композиция и расположение объектов"),
    "architecture": ("Архитектура", "форма строений и узнаваемые архитектурные элементы"),
    "details": ("Материалы и детали", "фактуры, отделка и предметы"),
    "landscape": ("Окружение", "ландшафт, растительность и фон"),
    "style": ("Свет и стиль", "свет, палитра и художественная обработка"),
}


def saved_image_choices(folder, card):
    rows = []
    for index, name in enumerate(reference_files(card), 1):
        try:
            path = media_path(folder, name)
        except ValueError:
            continue
        fallback = "Основной референс" if index == 1 else f"Референс {index}"
        caption = card.get("reference_labels", {}).get(name)
        rows.append((name, f"{fallback} · {caption}" if caption else fallback, path))
    return rows


class CharacterImage(QWidget):
    submitted = Signal(dict)

    def __init__(self, parent, db, state, card, references, *, source, selected_reference=None,
                 saved_prompt="", immediate=False, vault, add_files=None, group="characters"):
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
        self.group = group
        self.is_location = group == "locations"
        self.roles = LOCATION_ROLES if self.is_location else REFERENCE_ROLES
        self.can_add_files = add_files is not None
        self.needs_key = bool(immediate)
        self.key_configured = False
        self.manual_text = {}
        self.assembled = ""
        self.assembled_from = ""
        self.preferred_prompt = None
        self.reference_paths = {}
        self.reference_titles = {}
        self.reference_roles = {}
        source_picker = QWidget()
        source_picker.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        source_row = QHBoxLayout(source_picker)
        source_row.setContentsMargins(0, 0, 0, 0)
        group = QButtonGroup(self)
        self.source_buttons = {}
        for key, title in CHARACTER_IMAGE_SOURCES.items():
            caption = "По описанию" if self.is_location and key == "passport" else title
            tip = "Использовать описание и освещение из карточки локации." if caption != title else SOURCE_HELP[key]
            action = button(caption, lambda _checked, mode=key: self.switch_source(mode), tip=tip)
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

        self.reference_picker = QWidget()
        references_box = QVBoxLayout(self.reference_picker)
        references_box.setContentsMargins(0, 0, 0, 0)
        reference_actions = QHBoxLayout()
        self.reference_count = label("", "muted")
        reference_actions.addWidget(self.reference_count, 1)
        if self.can_add_files:
            reference_actions.addWidget(button("+ Файлы", add_files, tip="Добавить несколько изображений в карточку."))
        self.select_all = button("Все", lambda: self.set_attachments(), tip="Отметить все референсы для отправки.")
        self.select_one = button("Только этот", lambda: self.set_attachments(current_only=True),
                                 tip="Отметить только выделенное изображение.")
        reference_actions.addWidget(self.select_all)
        reference_actions.addWidget(self.select_one)
        references_box.addLayout(reference_actions)
        self.reference = describe(QListWidget(), "Отметьте файлы для запроса. Выделите строку, чтобы выбрать её роль.",
                                  name="Референсы для отправки")
        self.reference.setFixedHeight(88)
        self.reference.setIconSize(QSize(50, 34))
        self.reference.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.reference.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.reference.setUniformItemSizes(True)
        self.preview = MediaPreview()
        self.preview.setFixedHeight(88)
        describe(self.preview, "Предпросмотр выделенного файла. В запрос попадут отмеченные файлы.",
                 name="Предпросмотр референса")
        reference_media = QHBoxLayout()
        reference_media.addWidget(self.reference, 3)
        reference_media.addWidget(self.preview, 2)
        references_box.addLayout(reference_media)
        role_line = QHBoxLayout()
        role_line.addWidget(label("Роль выделенного", "muted"))
        self.role = describe(QComboBox(), "Назначьте, что генератор должен взять из выделенного изображения.",
                             name="Роль выделенного референса")
        for value, (title, _instruction) in self.roles.items():
            self.role.addItem(title, value)
        role_line.addWidget(self.role, 1)
        references_box.addLayout(role_line)
        self.form.addRow(self.reference_picker)
        self.saved = QComboBox()
        self.add_prompt = QCheckBox("Добавить сохранённый промт")
        self.add_prompt.setChecked(True)
        self.form.addRow(self.add_prompt)
        self.add_passport = QCheckBox("Добавить описание локации" if self.is_location else "Добавить внешность из паспорта")
        self.add_passport.setChecked(True)
        self.form.addRow(self.add_passport)
        self.form.addRow("Промт", describe(self.saved, "Выберите сохранённый промт карточки.", name="Сохранённый промт"))
        self.custom_task = QPlainTextEdit()
        self.custom_task.setFixedHeight(64)
        self.custom_task.setPlaceholderText("Например, общий план пустого перрона в утреннем тумане."
                                            if self.is_location else "Например, поясной портрет на фоне ночного вокзала.")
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
        self.reference_plan = label("", "muted")
        self.form.addRow(self.reference_plan)
        aside.addWidget(label("Настройки генерации", "section"))
        if immediate == "saved":
            aside.addWidget(label(f"Персонаж «{card['name']}»", "muted"))
        settings = QFormLayout()
        settings.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.providers, self.resolution = image_service_fields(settings, db, state.get("resolution", "HD"))
        aside.addLayout(settings)
        if self.is_location:
            aside.addWidget(label(f"Формат проекта · {state['aspect']}", "muted"))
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
        if immediate in {"new", "saved"}:
            aside.addWidget(label("Результат", "section"))
            aside.addWidget(self.output, 1)
            self.output.show_file(None, "Здесь появится изображение")
        else:
            self.output.hide()
            if self.is_location:
                aside.addWidget(label("Готовое изображение откроется в референсах выбранной локации.", "muted"))
            aside.addStretch(1)
        action = {"new": "Сохранить и генерировать", "saved": "Генерировать вариант",
                  "run": "Генерировать локацию"}.get(immediate, "Добавить в очередь")
        self.save_button = button(action, self.submit, True, tip="Подтвердить текущий источник и параметры.")
        self.requirement = label("", "muted")
        footer = QHBoxLayout()
        footer.setContentsMargins(10, 4, 10, 4)
        footer.addWidget(self.requirement, 1)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)

        self.reference.currentItemChanged.connect(self.show_reference)
        self.reference.currentItemChanged.connect(self.update_validation)
        self.reference.itemChanged.connect(self.render_source)
        self.role.currentIndexChanged.connect(self.change_role)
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
        self.has_passport = any(card.get(key) for key in CARD_FIELDS[self.group] if key not in {"name", "voice"})
        known_paths = set(self.reference_paths.values())
        chosen = {self.reference_paths[key] for key in self.selected_references()}
        had_references = bool(self.reference_paths)
        self.reference_paths = {key: path for key, _title, path in references}
        self.reference_titles = {key: title for key, title, _path in references}
        if not had_references and references:
            base = self.reference_paths.get(selected_reference, references[0][2])
            self.reference_roles = {path: role for path, role in self.reference_roles.items() if role != "base"}
            self.reference_roles[base] = "base"
        with QSignalBlocker(self.reference):
            self.reference.clear()
            for index, (key, title, path) in enumerate(references):
                item = QListWidgetItem(image_icon(path, 72), title, self.reference)
                item.setData(REFERENCE_ID, key)
                item.setToolTip(title)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                check = path not in known_paths or path in chosen
                item.setCheckState(Qt.CheckState.Checked if check else Qt.CheckState.Unchecked)
                self.update_role_title(item)
                if key == selected_reference or (index == 0 and selected_reference not in self.reference_paths):
                    self.reference.setCurrentItem(item)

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

    def selected_references(self):
        selected = [item.data(REFERENCE_ID) for row in range(self.reference.count())
                    if (item := self.reference.item(row)).checkState() == Qt.CheckState.Checked]
        selected.sort(key=lambda key: self.role_for(key) != "base")
        return selected

    def role_for(self, key):
        return self.reference_roles.get(self.reference_paths[key], "general")

    def update_role_title(self, item):
        key = item.data(REFERENCE_ID)
        title = self.reference_titles[key]
        role = self.role_for(key)
        item.setText(title if role == "general" else f"{self.roles[role][0]} · {title}")
        item.setToolTip(f"{title} · {self.roles[role][0]}")

    def change_role(self, *_):
        current = self.reference.currentItem()
        if not current:
            return
        role = self.role.currentData()
        if role == "base":
            self.reference_roles = {path: value for path, value in self.reference_roles.items() if value != "base"}
        self.reference_roles[self.reference_paths[current.data(REFERENCE_ID)]] = role
        with QSignalBlocker(self.reference):
            for row in range(self.reference.count()):
                self.update_role_title(self.reference.item(row))
        self.render_source()

    def set_attachments(self, *, current_only=False):
        current = self.reference.currentItem()
        with QSignalBlocker(self.reference):
            for row in range(self.reference.count()):
                item = self.reference.item(row)
                check = not current_only or item is current
                item.setCheckState(Qt.CheckState.Checked if check else Qt.CheckState.Unchecked)
        self.render_source()

    def show_reference(self, *_):
        current = self.reference.currentItem()
        key = current.data(REFERENCE_ID) if current else None
        path = self.reference_paths.get(key)
        self.preview.show_file(path, "Добавьте изображения во вкладке «Референсы»")
        self.select_one.setEnabled(current is not None)
        self.select_all.setEnabled(bool(self.reference.count()))
        self.role.setEnabled(current is not None)
        with QSignalBlocker(self.role):
            self.role.setCurrentIndex(self.role.findData(self.role_for(key)) if current else 0)

    def switch_source(self, mode):
        self.mode = mode
        self.source_buttons[mode].setChecked(True)
        self.render_source()

    def render_source(self, *_):
        mode = self.mode
        from_image = mode == "reference"
        missing_passport = mode == "passport" and not self.has_passport
        has_prompts = self.saved.count() > 1
        add_saved = mode == "passport" or (self.is_location and from_image)
        use_saved = mode == "prompt" or (add_saved and has_prompts and self.add_prompt.isChecked())
        help_text = SOURCE_HELP[mode]
        if self.is_location:
            help_text = {
                "passport": "Использует описание места и свет из карточки.",
                "reference": "Выберите несколько изображений и назначьте роли. К ним можно добавить описание и промт.",
                "prompt": "Использует выбранный промт или вашу задачу. Описание локации можно добавить отдельно.",
            }[mode]
        if missing_passport:
            help_text = ("Добавьте описание в карточке локации или напишите запрос здесь." if self.is_location else
                         "Паспорт пока пуст. Добавьте описание внешности или напишите запрос здесь.")
        elif from_image and not self.reference_paths:
            help_text = ("Добавьте изображения через «+ Файлы»." if self.can_add_files else
                         "Добавьте изображения во вкладке «Референсы» карточки.")
        self.hint.setText(help_text)
        self.form.setRowVisible(self.reference_picker, from_image)
        self.form.setRowVisible(self.add_prompt, add_saved and has_prompts)
        self.form.setRowVisible(self.add_passport, self.has_passport and (mode == "prompt" or (self.is_location and from_image)))
        self.form.setRowVisible(self.saved, use_saved and has_prompts)
        self.form.setRowVisible(self.custom_task, use_saved and self.saved.currentData() is None)
        self.editor.setPlaceholderText("Напишите, что взять из референсов или что изменить."
                                       if from_image else "Введите свой запрос или используйте собранный текст.")
        if from_image:
            self.show_reference()
        self.assembled, self.assembled_from = self.compose_request(use_saved)
        with QSignalBlocker(self.editor):
            self.editor.setPlainText(self.manual_text.get(mode, self.assembled))
        self.update_validation()

    def compose_request(self, use_saved):
        saved = self.saved.currentData() if use_saved else None
        task = (saved or self.custom_task.toPlainText()).strip() if use_saved else ""
        task_origin = f"промт «{self.saved.currentText()}»" if saved else "своя задача"
        if self.mode == "reference":
            selected = self.selected_references()
            if self.is_location and selected:
                included = [f"референсы · {len(selected)}"]
                if task:
                    included.append(task_origin)
                task = task or "Воссоздай локацию по отмеченным референсам."
                if self.has_passport and self.add_passport.isChecked():
                    included.append("описание локации")
                    task = location_reference_prompt(self.state, self.card, task)
                return task, ", ".join(included)
            task = "Объедини выбранные референсы в одно изображение персонажа." if len(selected) > 1 else ""
            return task, f"Референсы · {len(selected)}"
        if self.mode == "prompt" and not task:
            return "", ""
        if self.has_passport and (self.mode == "passport" or self.add_passport.isChecked()):
            if self.is_location:
                return location_reference_prompt(self.state, self.card, task), (
                    f"Описание локации и {task_origin}" if task else "Описание локации")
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
            ready = ready and not self.reference_problem()
        return ready

    def reference_problem(self):
        if self.mode != "reference":
            return ""
        selected = self.selected_references()
        if not selected:
            return "Отметьте хотя бы один референс."
        try:
            validate_image_references(self.providers.currentData(), [self.reference_paths[key] for key in selected])
        except ValueError as error:
            return str(error)
        except OSError:
            return "Один из файлов недоступен. Проверьте выбранные референсы."
        return ""

    def update_validation(self, *_):
        manual = self.mode in self.manual_text
        self.request_origin.setText("Ручная версия · «Собрать заново» применит данные карточки."
                                    if manual else f"В запросе · {self.assembled_from}")
        self.request_origin.setVisible((self.is_location or self.mode != "reference") and (manual or bool(self.assembled)))
        self.rebuild.setVisible(manual)
        provider_limit = IMAGE_REFERENCE_LIMITS[self.providers.currentData()]
        selected = self.selected_references()
        self.reference_count.setText(f"Выбрано {len(selected)}/{self.reference.count()} · до {provider_limit}")
        refs_in_request = self.mode == "reference" and bool(selected)
        if refs_in_request:
            roles = [f"{i}. {self.roles[self.role_for(key)][0]}" for i, key in enumerate(selected, 1)]
            self.reference_plan.setText("Роли в запросе · " + " · ".join(roles))
        self.form.setRowVisible(self.reference_plan, refs_in_request)
        instruction = "Запрос использует баланс выбранного сервиса."
        if self.character_name is not None and not self.character_name.text().strip():
            instruction = "Введите имя персонажа."
        elif problem := self.reference_problem():
            instruction = problem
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
        references = self.selected_references() if self.mode == "reference" else []
        text = self.editor.toPlainText().strip()
        if references:
            roles = [f"Изображение {i} — {self.roles[self.role_for(key)][1]}."
                     for i, key in enumerate(references, 1)]
            text = "\n".join([text, "", "Как использовать референсы", *roles])
        data = {"source": self.mode, "provider": self.providers.currentData(), "resolution": self.resolution.currentData(),
                "prompt": text, "reference_files": references}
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
