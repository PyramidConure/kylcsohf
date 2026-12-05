"""Clickable workflows and tab help for the film workspace."""

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QListWidget, QVBoxLayout

from .common import choices, label, surface
from .studio_widgets import studio_button

SECTIONS = {
    "project": ("Проект", "Создайте проект, выберите формат и запишите замысел. Здесь же находятся сценарий и план звука."),
    "scenes": ("Сцены", "Разбейте фильм на сцены, задайте их порядок, добавьте титры и соберите отдельную сцену."),
    "library": ("Библиотека", "Сохраните персонажей, локации, реквизит и стили. Привяжите их к кадрам для согласованности."),
    "frames": ("Кадры", "Соберите раскадровку из своих файлов или сгенерируйте изображения. Здесь задаются параметры кадра."),
    "queue": ("Очередь и версии", "Запустите задачи ИИ и проверьте результаты. Здесь же можно восстановить версию проекта."),
    "timeline": ("Таймлайн", "Добавьте музыку, диалоги, эффекты и субтитры, затем задайте время их появления."),
    "export": ("Экспорт", "Соберите MP4, трейлер или тизер. Откройте готовый файл или передайте его в публикации."),
}
STEP_NUMBERS = {section: number for number, section in enumerate(SECTIONS, 1)}
OPTIONAL_SHORT_STEPS = {"scenes", "library", "queue", "timeline"}

WORKFLOWS = {
    "film": (
        ("Создайте проект и вставьте сценарий", "project",
         "Нажмите «+ Проект» и выберите 16:9. В «Свой сценарий» вставьте готовый текст через Ctrl+V."),
        ("Разбейте фильм на сцены", "scenes",
         "В «+ Сцена» задайте место, действие и реплики. Например, «01. Прибытие» — героиня замечает сигнал на мониторе."),
        ("Подготовьте персонажей и стиль", "library",
         "Создайте карточку через «+ Карточка». Например, добавьте портрет героя в «Референсы» "
         "и привяжите его через «Связать с кадрами», когда кадры будут готовы."),
        ("Добавьте материал для кадра", "frames",
         "Укажите сцену и нажмите «Добавить файлы», чтобы загрузить видео или фото. "
         "Для нового изображения доступна кнопка «Генерировать кадр» с ChatGPT и Nano Banana."),
        ("Запустите задачу и проверьте результат", "queue",
         "Выберите задачу и нажмите «Запустить выбранную». Ключ сервиса добавляется через «Настроить ИИ». "
         "Готовое изображение можно выбрать в «Кадры → Варианты»."),
        ("Сведите звук и субтитры", "timeline",
         "Выберите «Музыка → + Элемент», укажите начало и длительность, затем нажмите «Прикрепить аудио». "
         "На дорожке «Субтитры» введите текст в редакторе элемента."),
        ("Соберите и откройте фильм", "export",
         "Выберите Full HD и нажмите «Собрать фильм». По окончании откройте новый MP4 через «Открыть файл»."),
    ),
    "short": (
        ("Создайте вертикальный проект", "project",
         "Нажмите «+ Проект» и выберите 9:16. В «Свой сценарий» можно вставить текст ролика через Ctrl+V."),
        ("Разбейте ролик на части", "scenes",
         "Если в ролике несколько эпизодов, нажмите «+ Сцена». Например, добавьте «Вступление» и «Демонстрация»."),
        ("Сохраните общий образ", "library",
         "Если в нескольких кадрах появляется один герой, создайте карточку через «+ Карточка» и добавьте портрет в «Референсы»."),
        ("Добавьте фото или видео", "frames",
         "Нажмите «Добавить файлы» и выберите фото или клипы. Для перестановки выберите кадр и нажмите «Раньше» или «Позже»."),
        ("Получите изображения из ИИ", "queue",
         "Если вы отправили кадр на генерацию, выделите задачу и нажмите «Запустить выбранную»."),
        ("Добавьте музыку или субтитры", "timeline",
         "Для первой надписи выберите «Субтитры → + Элемент» и задайте текст и время показа."),
        ("Соберите вертикальный MP4", "export",
         "Нажмите «Собрать фильм», затем «Открыть файл». Размер кадра берётся из настроек проекта."),
    ),
}


def step_text(section, workflow="film", *, has_project=False):
    if section == "project" and has_project:
        if workflow == "short":
            return "Проверьте 9:16 в брифе. Если фото или видео уже готовы, переходите к шагу 4 «Кадры»."
        return "Заполните бриф и откройте «Свой сценарий», чтобы вставить текст. Для черновика используйте «Сценарий с ИИ»."
    return WORKFLOWS.get(workflow, WORKFLOWS["film"])[STEP_NUMBERS[section] - 1][2]


class StudioGuide(QDialog):
    def __init__(self, parent, workflow, has_project):
        super().__init__(parent)
        self.setWindowTitle("Работа по шагам")
        self.resize(735, 405)
        self.has_project = has_project
        layout = QVBoxLayout(self)
        self.route = QComboBox()
        choices(self.route, (("Фильм · 16:9", "film"), ("Shorts и Reels · 9:16", "short")), workflow)
        self.route.setAccessibleName("Маршрут работы")
        self.route.setToolTip("Выберите формат работы, чтобы увидеть нужные шаги.")
        layout.addWidget(self.route)
        middle = QHBoxLayout()
        self.steps = QListWidget()
        self.steps.setObjectName("studioGuideSteps")
        self.steps.setAccessibleName("Пошаговый список инструментов")
        self.steps.setWordWrap(True)
        self.steps.setMinimumWidth(254)
        middle.addWidget(self.steps, 1)
        card, details = surface()
        self.title = label("", "section")
        self.instructions = label("")
        self.hint = label("", "muted")
        for item in (self.title, self.instructions, self.hint):
            details.addWidget(item)
        details.addStretch(1)
        middle.addWidget(card, 2)
        layout.addLayout(middle, 1)
        row = QHBoxLayout()
        self.back = studio_button("Предыдущий шаг", lambda: self.steps.setCurrentRow(self.steps.currentRow() - 1),
                                  tip="Показать предыдущий шаг.")
        self.forward = studio_button("Следующий шаг", lambda: self.steps.setCurrentRow(self.steps.currentRow() + 1),
                                     tip="Показать следующий шаг.")
        self.jump = studio_button("Перейти к шагу", self.accept, True, tip="Закрыть инструкцию и открыть выбранную вкладку.")
        row.addWidget(self.back)
        row.addWidget(self.forward)
        row.addStretch(1)
        row.addWidget(studio_button("Закрыть", self.reject, tip="Вернуться в киностудию."))
        row.addWidget(self.jump)
        layout.addLayout(row)
        self.route.currentIndexChanged.connect(self.load_steps)
        self.steps.currentRowChanged.connect(self.show_step)
        self.load_steps()

    def load_steps(self):
        selected = max(0, self.steps.currentRow())
        workflow = self.route.currentData()
        self.steps.clear()
        for _, section, _ in WORKFLOWS[workflow]:
            number = STEP_NUMBERS[section]
            optional = " · по желанию" if workflow == "short" and section in OPTIONAL_SHORT_STEPS else ""
            self.steps.addItem(f"{number}. {SECTIONS[section][0]}{optional}")
            item = self.steps.item(number - 1)
            item.setSizeHint(QSize(0, 36))
            item.setToolTip(step_text(section, workflow, has_project=self.has_project))
        self.steps.setCurrentRow(selected)

    @property
    def destination(self):
        return WORKFLOWS[self.route.currentData()][max(0, self.steps.currentRow())][1]

    def show_step(self, index):
        if index < 0:
            return
        workflow = self.route.currentData()
        steps = WORKFLOWS[workflow]
        title, section, _ = steps[index]
        number = STEP_NUMBERS[section]
        self.title.setText(f"Шаг {number} из {len(SECTIONS)} · {title}")
        self.instructions.setText(step_text(section, workflow, has_project=self.has_project))
        notes = []
        if workflow == "short" and section in OPTIONAL_SHORT_STEPS:
            notes.append("Этот шаг можно пропустить.")
        if not self.has_project and section != "project":
            notes.append("Сначала создайте проект.")
        self.hint.setText(" ".join(notes))
        self.hint.setVisible(bool(notes))
        self.jump.setText(f"Перейти к шагу {number}" if self.has_project else "Создать проект")
        self.back.setEnabled(index > 0)
        self.forward.setEnabled(index < len(steps) - 1)
