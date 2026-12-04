from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QListWidget, QPlainTextEdit, QVBoxLayout

from .common import button, label


class PromptSourceDialog(QDialog):
    def __init__(self, parent, title, sources):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(690, 450)
        self.sources = sources
        layout = QVBoxLayout(self)
        layout.addWidget(label(title, "section"))
        row = QHBoxLayout()
        self.items = QListWidget()
        self.items.setAccessibleName("Варианты для подстановки")
        self.items.setWordWrap(True)
        self.items.addItems([source.title for source in sources])
        row.addWidget(self.items, 2)
        detail = QVBoxLayout()
        self.summary = label("", "muted")
        detail.addWidget(self.summary)
        self.preview = QPlainTextEdit()
        self.preview.setAccessibleName("Описание выбранного варианта")
        self.preview.setReadOnly(True)
        detail.addWidget(self.preview, 1)
        row.addLayout(detail, 3)
        layout.addLayout(row, 1)
        layout.addWidget(label("Ваши правки сохранятся. Ранее подставленные поля обновятся.", "muted"))
        self.replace_brief = QCheckBox("Заменить весь бриф, включая мои правки")
        layout.addWidget(self.replace_brief)
        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(button("Отмена", self.reject))
        accept = button("Подставить", self.accept, True)
        accept.setDefault(True)
        actions.addWidget(accept)
        layout.addLayout(actions)
        self.items.currentRowChanged.connect(self.show_source)
        self.items.itemDoubleClicked.connect(self.accept)
        self.items.setCurrentRow(0)

    @property
    def selected_source(self):
        return self.sources[self.items.currentRow()]

    def show_source(self, row):
        if row < 0:
            return
        source = self.sources[row]
        self.summary.setText(source.summary)
        self.preview.setPlainText(f"Первый кадр\n{source.hook}\n\n"
                                  f"Развитие\n{source.fields['материал сцены']}\n\n"
                                  f"Визуальный стиль\n{source.fields['визуальный стиль']}")
