import json

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from ..chat import KEY_NAME
from ..prompt_projects import BRIEF_DEFAULTS, PROJECTS, autofill_fields
from ..prompts import LONG_FIELDS, PROMPTS, PROMPT_BY_KEY
from ..studio import prompt_fields, run_project_ideas, saved_ideas
from ..studio_store import StudioStore
from .common import button, choices, describe, label, surface
from .prompt_sources import IdeaDialog, PromptSourceDialog

FAVORITES_KEY = "prompt_favorites"


class PromptLibrary(QWidget):
    insert_requested = Signal(str, str)
    closed = Signal()

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.db = window.db
        self.project_key = None
        self.values = {}
        self.automatic = {}
        self.source_title = ""
        self.context_fields = autofill_fields()
        self.generated_ideas = {}
        self.dirty = False
        self.favorites = self.load_favorites()
        self.selected = None
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(500)
        self.save_timer.timeout.connect(lambda: self.window.guard(self.flush))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel, layout = surface("promptLibrary")
        outer.addWidget(panel)
        heading = QHBoxLayout()
        heading.addWidget(label("Промты для видео", "section"), 1)
        self.projects_button = button("Готовые проекты", lambda: self.choose_source("Готовые проекты", PROJECTS),
                                      tip="Подставить бриф из набора готовых проектов.")
        self.ideas_button = button("Идеи", lambda: self.window.guard(self.choose_idea),
                                   tip="Выбрать готовую идею или получить новые варианты через ИИ.")
        heading.addWidget(self.projects_button)
        heading.addWidget(self.ideas_button)
        heading.addWidget(button("К диалогу", self.closed.emit, tip="Вернуться к текущей беседе. Бриф сохраняется."))
        layout.addLayout(heading)
        self.project_label = label("", "muted")
        layout.addWidget(self.project_label)
        context = QHBoxLayout()
        context.addWidget(label("Аккаунт", "muted"))
        self.accounts = QComboBox()
        describe(self.accounts, "Подставить тематику, язык и аудиторию выбранного аккаунта.", name="Аккаунт для автозаполнения")
        self.accounts.setMaximumWidth(360)
        context.addWidget(self.accounts, 1)
        context.addWidget(label("Видеопроект", "muted"))
        self.studio_projects = QComboBox()
        describe(self.studio_projects, "Использовать данные выбранного фильма в шаблонах.",
                 name="Видеопроект для автозаполнения")
        self.studio_projects.setMaximumWidth(330)
        context.addWidget(self.studio_projects, 1)
        context.addWidget(button("+ Из брифа", lambda: self.window.guard(self.create_studio_project),
                                 tip="Создать видеопроект из заполненного брифа и открыть его в киностудии."))
        layout.addLayout(context)
        self.context_note = label("", "muted")
        layout.addWidget(self.context_note)
        heading.addWidget(button("Киностудия", lambda: self.window.navigate("studio"),
                                 tip="Перейти из библиотеки промтов к сценам, кадрам и экспорту."))

        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Название или задача")
        describe(self.search, "Найти шаблон по названию, теме или назначению.", name="Поиск по промтам")
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        self.category = QComboBox()
        self.category.addItems(["Все категории", *dict.fromkeys(prompt.category for prompt in PROMPTS)])
        describe(self.category, "Показать шаблоны для выбранного этапа.", name="Категория промта")
        filters.addWidget(self.category)
        self.only_favorites = button("Избранное", self.filter, tip="Показать только отмеченные звёздочкой шаблоны.")
        self.only_favorites.setObjectName("promptFilter")
        self.only_favorites.setCheckable(True)
        filters.addWidget(self.only_favorites)
        layout.addLayout(filters)

        columns = QHBoxLayout()
        columns.setSpacing(12)
        self.items = QListWidget()
        self.items.setObjectName("promptList")
        self.items.setAccessibleName("Список промтов")
        self.items.setWordWrap(True)
        self.items.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items.setMinimumWidth(166)
        self.items.setMaximumWidth(228)
        columns.addWidget(self.items, 1)

        detail = QVBoxLayout()
        title_row = QHBoxLayout()
        self.title = label("", "section")
        title_row.addWidget(self.title, 1)
        self.favorite_button = button("☆", lambda: self.window.guard(self.toggle_favorite),
                                      tip="Добавить текущий шаблон в избранное или снять отметку.")
        self.favorite_button.setAccessibleName("Отметить шаблон в избранном")
        self.favorite_button.setFixedWidth(34)
        title_row.addWidget(self.favorite_button)
        detail.addLayout(title_row)
        self.summary = label("", "muted")
        detail.addWidget(self.summary)

        self.tabs = QTabWidget()
        self.form = QScrollArea()
        self.form.setWidgetResizable(True)
        self.form.setFrameShape(QFrame.Shape.NoFrame)
        self.form.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tabs.addTab(self.form, "Параметры")
        self.tabs.setTabToolTip(0, "Заполнить параметры выбранного шаблона.")
        self.preview = QPlainTextEdit()
        self.preview.setAccessibleName("Готовый промт")
        self.preview.setReadOnly(True)
        self.preview.setMinimumWidth(168)
        self.tabs.addTab(self.preview, "Готовый промт")
        self.tabs.setTabToolTip(1, "Просмотреть текст промта с подставленными параметрами.")
        detail.addWidget(self.tabs, 1)

        self.progress = label("", "chatFootnote")
        detail.addWidget(self.progress)
        actions = QHBoxLayout()
        self.autofill_button = button("Автозаполнение", self.fill_from_context,
                                      tip="Взять подходящие поля из выбранного проекта и аккаунта.")
        self.copy_button = button("Копировать", self.copy, tip="Скопировать готовый текст промта.")
        actions.addWidget(self.autofill_button)
        actions.addWidget(self.copy_button)
        actions.addStretch(1)
        self.insert_button = button("Вставить в черновик", self.insert, True,
                                    tip="Добавить текст в поле текущей беседы для дальнейшей правки или отправки.")
        actions.addWidget(self.insert_button)
        detail.addLayout(actions)
        columns.addLayout(detail, 3)
        layout.addLayout(columns, 1)

        self.items.currentItemChanged.connect(self.show_prompt)
        self.search.textChanged.connect(self.filter)
        self.category.currentIndexChanged.connect(self.filter)
        self.accounts.currentIndexChanged.connect(self.update_account_context)
        self.studio_projects.currentIndexChanged.connect(self.switch_studio_project)
        self.filter()

    def load_favorites(self):
        try:
            data = json.loads(self.db.setting(FAVORITES_KEY, "[]"))
        except ValueError:
            return set()
        if not isinstance(data, list):
            return set()
        return {key for key in data if isinstance(key, str) and key in PROMPT_BY_KEY}

    def set_conversation(self, chat_id, account=None):
        key = f"prompt_brief/{chat_id or 'new'}"
        preferred = account["id"] if account else None
        if self.project_key == key and self.accounts.currentData() is not None:
            preferred = self.accounts.currentData()
        choices(self.accounts, ((f"{row['platform']} · {row['name']}", row["id"])
                                for row in self.db.accounts()), preferred, first="Без аккаунта")
        self.accounts.setCurrentIndex(max(0, self.accounts.findData(preferred)))
        self.update_account_context()
        if self.project_key == key:
            self.load_studio_projects(self.studio_projects.currentData())
            return
        self.flush()
        self.project_key = key
        try:
            data = json.loads(self.db.setting(key, "{}"))
        except ValueError:
            data = {}
        state = data if isinstance(data, dict) and isinstance(data.get("values"), dict) else {"values": data}
        values = state["values"]
        markers = state.get("automatic", {})
        self.values = {k: v for k, v in values.items() if isinstance(v, str)} if isinstance(values, dict) else {}
        self.automatic = (
            {name: kind for name, kind in markers.items() if name in self.values and kind in ("context", "preset", "default", "studio")}
            if isinstance(markers, dict) else {}
        )
        self.source_title = state.get("source", "") if isinstance(state.get("source"), str) else ""
        self.load_studio_projects(state.get("studio"))
        self.show_prompt(self.items.currentItem())

    def load_studio_projects(self, preferred=None):
        projects = StudioStore(self.db).projects()
        blocked = self.studio_projects.blockSignals(True)
        choices(self.studio_projects, ((item["title"], item["id"]) for item in projects),
                preferred, first="Без проекта")
        self.studio_projects.setCurrentIndex(max(0, self.studio_projects.findData(preferred)))
        self.studio_projects.blockSignals(blocked)

    def switch_studio_project(self):
        self.fill_from_context()

    def studio_context(self):
        identifier = self.studio_projects.currentData()
        return prompt_fields(StudioStore(self.db).project(identifier)[1]) if identifier is not None else {}

    def create_studio_project(self):
        studio = self.window.page("studio")
        identifier = studio.new_project(self.values, self.source_title)
        if identifier is not None:
            self.load_studio_projects(identifier)
            self.dirty = True
            self.flush()
            self.window.navigate("studio")

    def update_account_context(self):
        identifier = self.accounts.currentData()
        account = self.db.account(identifier) if identifier is not None else None
        self.account_topic = (account.get("topic") or "") if account else ""
        self.context_fields = autofill_fields(account)
        self.context_note.setText("Настройки аккаунта и рабочие значения" if account else "Рабочие значения для короткого видео")

    def serialize(self):
        return json.dumps({"values": self.values, "automatic": self.automatic, "source": self.source_title,
                           "studio": self.studio_projects.currentData()},
                          ensure_ascii=False)

    def continue_in_conversation(self, chat_id):
        if self.project_key != "prompt_brief/new":
            return
        key = f"prompt_brief/{chat_id}"
        self.db.settings({self.project_key: "{}", key: self.serialize()})
        self.save_timer.stop()
        self.project_key = key
        self.dirty = False

    def flush(self):
        if self.project_key is not None and self.dirty and self.db.path.exists():
            self.db.settings({self.project_key: self.serialize()})
            self.dirty = False
            self.save_timer.stop()

    def filter(self):
        previous = self.selected.key if self.selected else None
        terms = self.search.text().casefold().split()
        category = self.category.currentText() if self.category.currentIndex() else None
        match = None
        self.items.blockSignals(True)
        self.items.clear()
        for prompt in PROMPTS:
            if category and prompt.category != category:
                continue
            starred = prompt.key in self.favorites
            if self.only_favorites.isChecked() and not starred:
                continue
            searchable = f"{prompt.title} {prompt.summary} {prompt.text}".casefold()
            if not all(term in searchable for term in terms):
                continue
            item = QListWidgetItem(f"★  {prompt.title}" if starred else prompt.title)
            item.setData(Qt.ItemDataRole.UserRole, prompt.key)
            item.setToolTip(prompt.title)
            self.items.addItem(item)
            if prompt.key == previous:
                match = item
        self.items.setCurrentItem(match or self.items.item(0))
        self.items.blockSignals(False)
        self.show_prompt(self.items.currentItem())

    def select_template(self, key):
        self.selected = PROMPT_BY_KEY[key]
        self.search.blockSignals(True)
        self.category.blockSignals(True)
        self.search.clear()
        self.category.setCurrentIndex(0)
        self.only_favorites.setChecked(False)
        self.search.blockSignals(False)
        self.category.blockSignals(False)
        self.filter()
        self.tabs.setCurrentWidget(self.form)
        self.items.scrollToItem(self.items.currentItem())

    def toggle_favorite(self):
        if self.selected is None:
            return
        updated = self.favorites ^ {self.selected.key}
        self.db.settings({FAVORITES_KEY: json.dumps(sorted(updated))})
        self.favorites = updated
        self.filter()

    def show_prompt(self, item, _previous=None):
        self.selected = PROMPT_BY_KEY[item.data(Qt.ItemDataRole.UserRole)] if item else None
        prompt = self.selected
        self.project_label.setVisible(bool(self.source_title))
        self.project_label.setText(f"Проект · {self.source_title}" if self.source_title else "")
        self.title.setText(prompt.title if prompt else "Промты не найдены")
        self.summary.setText(prompt.summary if prompt else "Измените запрос, категорию или фильтр избранного.")
        is_favorite = prompt is not None and prompt.key in self.favorites
        self.favorite_button.setText("★" if is_favorite else "☆")
        favorite_action = "Убрать из избранного" if is_favorite else "Добавить в избранное"
        self.favorite_button.setAccessibleName(favorite_action)
        self.favorite_button.setToolTip(favorite_action)

        form_page = QWidget()
        fields = QVBoxLayout(form_page)
        fields.setContentsMargins(10, 8, 10, 8)
        if prompt:
            for name in prompt.fields:
                caption = name[0].upper() + name[1:]
                fields.addWidget(label(caption, "muted"))
                value = self.values.get(name, "")
                if name in LONG_FIELDS:
                    editor = QPlainTextEdit(value)
                    editor.setFixedHeight(72)
                    editor.textChanged.connect(
                        lambda field=name, source=editor: self.update_value(field, source.toPlainText()))
                else:
                    editor = QLineEdit(value)
                    editor.setMaxLength(800)
                    editor.setCursorPosition(0)
                    editor.textChanged.connect(lambda text, field=name: self.update_value(field, text))
                editor.setAccessibleName(caption)
                editor.setProperty("promptField", name)
                editor.setPlaceholderText(caption)
                fields.addWidget(editor)
        fields.addStretch(1)
        self.form.setWidget(form_page)
        for control in (self.favorite_button, self.copy_button, self.insert_button, self.autofill_button):
            control.setEnabled(prompt is not None)
        self.update_preview()
        self.preview.verticalScrollBar().setValue(0)

    def update_value(self, name, value):
        self.automatic.pop(name, None)
        if value.strip():
            self.values[name] = value
        else:
            self.values.pop(name, None)
        self.dirty = True
        self.save_timer.start()
        self.update_preview()

    def update_preview(self):
        if self.selected is None:
            self.preview.clear()
            self.progress.clear()
            return
        scroll = self.preview.verticalScrollBar()
        position = scroll.value()
        self.preview.setPlainText(self.selected.render(self.values))
        scroll.setValue(position)
        remaining = self.missing_fields()
        filled = len(self.selected.fields) - len(remaining)
        self.progress.setText(f"Заполнено {filled} из {len(self.selected.fields)}")

    def missing_fields(self):
        return [field for field in self.selected.fields if not self.values.get(field, "").strip()]

    def choose_source(self, title, sources):
        picker = PromptSourceDialog(self, title, sources)
        if picker.exec() == QDialog.DialogCode.Accepted:
            self.fill(picker.selected_source, replace_brief=picker.replace_brief.isChecked())
            self.tabs.setCurrentWidget(self.preview)
            self.window.notice(f"Выбран проект «{self.source_title}».")
        picker.deleteLater()

    def choose_idea(self):
        chat = self.window.page("chat")
        model = chat.model.currentText().strip()
        brief = {**self.context_fields, **self.studio_context(), **self.values}
        topic = brief.get("замысел") or self.account_topic
        key = (self.project_key, model)
        store = StudioStore(self.db)
        identifier = self.studio_projects.currentData()
        generated = saved_ideas(store.project(identifier)[1]) if identifier is not None else self.generated_ideas.get(key, ())
        picker = IdeaDialog(self, model, topic,
                            lambda text: run_project_ideas(store, chat.service, identifier, model, text, brief),
                            configured=bool(self.window.vault.get(KEY_NAME)), generated=generated)
        result = picker.exec()
        if picker.generated and identifier is None:
            self.generated_ideas[key] = picker.generated
        if result == QDialog.DialogCode.Accepted:
            self.fill(picker.selected_source, replace_brief=picker.replace_brief.isChecked())
            self.tabs.setCurrentWidget(self.preview)
        elif result == IdeaDialog.SETTINGS:
            self.window.open_chat_settings()
        picker.deleteLater()

    def fill_from_context(self):
        previous = self.values.copy()
        self.fill()
        self.tabs.setCurrentWidget(self.form)
        if self.values == previous:
            self.window.notice("Доступные параметры уже заполнены.")
        else:
            self.window.notice("Автозаполнение обновило параметры проекта.")

    def fill(self, source=None, *, replace_brief=False):
        origins = {"context", "default", "studio"} if source is None else {"context", "default", "studio", "preset"}
        if replace_brief:
            self.values.clear()
            self.automatic.clear()
        else:
            for name, origin in tuple(self.automatic.items()):
                if origin in origins:
                    self.automatic.pop(name)
                    self.values.pop(name, None)
        if source is not None:
            self.source_title = source.title
            self.add_values(source.fields, "preset")
        self.add_values(self.studio_context(), "studio")
        self.add_values(self.context_fields, "context")
        if source is None:
            names = (self.selected or PROMPT_BY_KEY["brief"]).fields
            self.add_values({name: BRIEF_DEFAULTS[name] for name in names if name in BRIEF_DEFAULTS}, "default")
        self.dirty = True
        self.save_timer.start()
        if self.selected is None:
            self.select_template("brief")
        else:
            self.show_prompt(self.items.currentItem())

    def add_values(self, values, origin):
        for name, value in values.items():
            if not self.values.get(name, "").strip():
                self.values[name] = value
                self.automatic[name] = origin

    def copy(self):
        if self.selected:
            QGuiApplication.clipboard().setText(self.selected.render(self.values))
            self.window.notice("Промт скопирован.")

    def insert(self):
        if self.selected is None:
            return
        remaining = self.missing_fields()
        self.insert_requested.emit(self.selected.render(self.values), f"[{remaining[0]}]" if remaining else "")
