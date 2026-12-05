from PySide6.QtCore import QThreadPool, Slot
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLineEdit, QListWidget, QPlainTextEdit, QVBoxLayout

from ..prompt_projects import IDEAS
from .common import Worker, button, describe, label


class PromptSourceDialog(QDialog):
    def __init__(self, parent, title, sources):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(690, 450)
        layout = QVBoxLayout(self)
        layout.addWidget(label(title, "section"))
        row = QHBoxLayout()
        self.items = QListWidget()
        describe(self.items, "Выберите вариант, чтобы прочитать описание справа.", name="Варианты для подстановки")
        self.items.setWordWrap(True)
        row.addWidget(self.items, 2)
        detail = QVBoxLayout()
        self.summary = label("", "muted")
        detail.addWidget(self.summary)
        self.preview = QPlainTextEdit()
        describe(self.preview, "Показывает первый кадр, развитие и визуальный стиль выбранного варианта.",
                 name="Описание выбранного варианта")
        self.preview.setReadOnly(True)
        detail.addWidget(self.preview, 1)
        row.addLayout(detail, 3)
        layout.addLayout(row, 1)
        layout.addWidget(label("Ваши правки сохранятся. Ранее подставленные поля обновятся.", "muted"))
        self.replace_brief = QCheckBox("Заменить весь бриф, включая мои правки")
        describe(self.replace_brief, "Подставить вариант во все поля брифа, включая заполненные вручную.")
        layout.addWidget(self.replace_brief)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.cancel_button = button("Отмена", self.reject, tip="Закрыть список без применения варианта.")
        actions.addWidget(self.cancel_button)
        self.accept_button = button("Подставить", self.accept, True, tip="Использовать выделенный вариант в брифе.")
        self.accept_button.setDefault(True)
        actions.addWidget(self.accept_button)
        layout.addLayout(actions)
        self.items.currentRowChanged.connect(self.show_source)
        self.items.itemDoubleClicked.connect(self.accept)
        self.set_sources(sources)

    def set_sources(self, sources):
        self.sources = sources
        self.items.clear()
        self.items.addItems([source.title for source in sources])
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


class IdeaDialog(PromptSourceDialog):
    SETTINGS = 2

    def __init__(self, parent, model, topic, generate, *, configured, generated=()):
        super().__init__(parent, "Идеи для роликов", generated or IDEAS)
        self.generate = generate
        self.generated = generated
        self.model = model
        self.configured = configured
        self.worker = None
        self.resize(760, 550)
        row = QHBoxLayout()
        self.topic = QLineEdit(topic)
        self.topic.setMaxLength(600)
        self.topic.setPlaceholderText("Тема ролика для генерации")
        describe(self.topic, "Опишите тему, главного героя или жанр. От темы будут зависеть три идеи.",
                 name="Тема для генерации идей")
        row.addWidget(self.topic, 1)
        self.generate_button = button("Сгенерировать 3 идеи", self.start, True,
                                      tip="Отправить тему и параметры брифа в OpenAI для трёх новых вариантов.")
        row.addWidget(self.generate_button)
        self.layout().insertLayout(1, row)
        tools = QHBoxLayout()
        self.status = label("", "muted")
        tools.addWidget(self.status, 1)
        self.bank_button = button("Готовые идеи", self.show_bank,
                                  tip="Вернуться к списку готовых идей, доступных без API-ключа.")
        tools.addWidget(self.bank_button)
        if not configured:
            tools.addWidget(button("Подключить OpenAI", lambda: self.done(self.SETTINGS),
                                   tip="Открыть настройки для сохранения OpenAI API-ключа."))
        self.layout().insertLayout(2, tools)
        self.topic.textChanged.connect(self.update_buttons)
        self.status.setText(f"Идеи ИИ · {model}" if generated else self.bank_status())
        self.update_buttons()

    def bank_status(self):
        if self.configured:
            return f"Готовые идеи · модель для генерации {self.model}"
        return "Готовые идеи. Для генерации подключите OpenAI."

    def show_bank(self):
        self.set_sources(IDEAS)
        self.status.setText(self.bank_status())
        self.update_buttons()

    def update_buttons(self):
        ready = self.worker is None
        self.generate_button.setEnabled(ready and self.configured and bool(self.topic.text().strip()))
        self.topic.setEnabled(ready)
        self.bank_button.setEnabled(ready and self.sources is not IDEAS)
        self.accept_button.setEnabled(ready)
        self.cancel_button.setEnabled(ready)

    def start(self):
        topic = self.topic.text().strip()
        if self.worker or not topic or not self.configured:
            return
        self.status.setText(f"Генерирую идеи · {self.model}…")
        generate = self.generate
        self.worker = Worker("Генерация видеоидей", lambda: generate(topic))
        self.worker.signals.completed.connect(self.finished_generation)
        self.worker.signals.error.connect(self.failed_generation)
        self.update_buttons()
        QThreadPool.globalInstance().start(self.worker)

    @Slot(object)
    def finished_generation(self, sources):
        self.worker = None
        self.generated = sources
        self.set_sources(sources)
        self.status.setText(f"Идеи ИИ · {self.model}")
        self.update_buttons()

    @Slot(str)
    def failed_generation(self, reason):
        self.worker = None
        self.status.setText(reason)
        self.update_buttons()

    def accept(self):
        if self.worker is None:
            super().accept()

    def reject(self):
        if self.worker is None:
            super().reject()

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
        else:
            super().closeEvent(event)
