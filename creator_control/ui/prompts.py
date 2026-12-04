from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QVBoxLayout, QWidget

from ..prompts import PROMPTS, PROMPT_BY_KEY
from .common import button, label, surface


class PromptLibrary(QWidget):
    insert_requested = Signal(str)
    closed = Signal()

    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel, layout = surface("promptLibrary")
        outer.addWidget(panel)
        heading = QHBoxLayout()
        heading.addWidget(label("Промты для видео", "section"), 1)
        heading.addWidget(button("К диалогу", self.closed.emit))
        layout.addLayout(heading)

        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Найти промт")
        self.search.setAccessibleName("Поиск по промтам")
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        self.category = QComboBox()
        self.category.addItems(["Все категории", *dict.fromkeys(prompt.category for prompt in PROMPTS)])
        self.category.setAccessibleName("Категория промта")
        filters.addWidget(self.category)
        layout.addLayout(filters)

        columns = QHBoxLayout()
        self.items = QListWidget()
        self.items.setObjectName("promptList")
        self.items.setAccessibleName("Список промтов")
        self.items.setWordWrap(True)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items.setMinimumWidth(170)
        self.items.setMaximumWidth(228)
        columns.addWidget(self.items, 1)

        detail = QVBoxLayout()
        self.title = label("", "section")
        self.summary = label("", "muted")
        detail.addWidget(self.title)
        detail.addWidget(self.summary)
        self.preview = QPlainTextEdit()
        self.preview.setAccessibleName("Текст промта")
        self.preview.setReadOnly(True)
        self.preview.setMinimumWidth(180)
        detail.addWidget(self.preview, 1)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.insert_button = button("Вставить в черновик", self.insert, True)
        actions.addWidget(self.insert_button)
        detail.addLayout(actions)
        columns.addLayout(detail, 3)
        layout.addLayout(columns, 1)

        self.items.currentItemChanged.connect(self.show_prompt)
        self.items.itemActivated.connect(self.insert)
        self.search.textChanged.connect(self.filter)
        self.category.currentIndexChanged.connect(self.filter)
        self.filter()

    def filter(self):
        current = self.items.currentItem()
        previous = current.data(Qt.ItemDataRole.UserRole) if current else None
        terms = self.search.text().casefold().split()
        selected = self.category.currentIndex()
        match = None
        self.items.blockSignals(True)
        self.items.clear()
        for prompt in PROMPTS:
            if selected and prompt.category != self.category.currentText():
                continue
            searchable = f"{prompt.title} {prompt.summary} {prompt.text}".casefold()
            if not all(term in searchable for term in terms):
                continue
            item = QListWidgetItem(prompt.title)
            item.setData(Qt.ItemDataRole.UserRole, prompt.key)
            self.items.addItem(item)
            if prompt.key == previous:
                match = item
        self.items.setCurrentItem(match or self.items.item(0))
        self.items.blockSignals(False)
        self.show_prompt(self.items.currentItem())

    def show_prompt(self, item, _previous=None):
        prompt = PROMPT_BY_KEY[item.data(Qt.ItemDataRole.UserRole)] if item else None
        self.title.setText(prompt.title if prompt else "Промты не найдены")
        self.summary.setText(prompt.summary if prompt else "Измените запрос или выберите другую категорию.")
        self.preview.setPlainText(prompt.text if prompt else "")
        self.insert_button.setEnabled(prompt is not None)

    def insert(self):
        if item := self.items.currentItem():
            self.insert_requested.emit(PROMPT_BY_KEY[item.data(Qt.ItemDataRole.UserRole)].text)
