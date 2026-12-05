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
    "timeline": ("Таймлайн", "Выстройте звук и титры по времени. Доступен в профессиональном режиме."),
    "export": ("Экспорт", "Соберите MP4, трейлер или тизер. Откройте готовый файл или передайте его в публикации."),
}

WORKFLOWS = {
    "film": (
        ("Создать проект и сценарий", "project",
         "Для фильма выберите 16:9. Нажмите «Свой сценарий», чтобы вставить текст, набрать его или открыть файл. "
         "Чтобы получить черновик, укажите замысел в брифе и нажмите «Сценарий с ИИ»."),
        ("Разделить фильм на сцены", "scenes",
         "Нажмите «+ Сцена». Задайте место, действие и реплики. Открывающие и финальные титры добавляются кнопкой «+ Титры»."),
        ("Подготовить персонажей и стиль", "library",
         "Добавьте карточки и референсы. Character Lock добавляет зафиксированные детали персонажа в промт и передаёт "
         "связанные изображения генератору. Привяжите карточки в редакторе кадра."),
        ("Подготовить кадры и клипы", "frames",
         "Выберите сцену. Кнопка «Добавить файлы» делает кадры из сохранённых фото и клипов. "
         "Для нового изображения нажмите «Генерировать кадр» и выберите ChatGPT или Nano Banana."),
        ("Запустить генерацию", "queue",
         "Выберите задачу и нажмите «Запустить выбранную». После результата вернитесь в «Кадры → Варианты», "
         "чтобы выбрать изображение. Запуск очереди может расходовать баланс API."),
        ("Свести звук и субтитры", "timeline",
         "Выберите дорожку, добавьте элемент и задайте время начала. Для диалогов, музыки и эффектов "
         "прикрепите аудиофайл. Текст субтитров вводится в редакторе элемента."),
        ("Собрать и открыть фильм", "export",
         "Выберите качество и нажмите «Собрать фильм». По окончании нажмите «Открыть файл». "
         "Главы и видео сохраняются в MP4, субтитры — в SRT рядом с ним."),
    ),
    "short": (
        ("Создать вертикальный проект", "project", "После «+ Проект» выберите 9:16 для Shorts и Reels."),
        ("Подготовить кадры", "frames",
         "Нажмите «Добавить файлы» и выберите фото или видео. Кнопки «Раньше» и «Позже» меняют порядок кадров, "
         "а «Правка кадра» открывает длительность и описание. Для нового изображения добавьте кадр, выберите "
         "«Генерировать кадр» и запустите задачу в очереди."),
        ("Добавить звук и субтитры", "timeline",
         "Если нужно, добавьте музыку, реплики или субтитры на таймлайн. "
         "При переходе на этот шаг включается профессиональный режим."),
        ("Собрать MP4", "export",
         "Нажмите «Собрать фильм». Выберите готовый MP4 для просмотра или переноса в черновик публикации."),
    ),
}


class StudioGuide(QDialog):
    def __init__(self, parent, workflow, has_project):
        super().__init__(parent)
        self.setWindowTitle("Работа по шагам")
        self.resize(690, 380)
        self.has_project = has_project
        layout = QVBoxLayout(self)
        self.route = QComboBox()
        choices(self.route, (("Фильм со сценами и ИИ", "film"), ("Shorts и Reels", "short")), workflow)
        self.route.setAccessibleName("Маршрут работы")
        self.route.setToolTip("Выберите формат работы, чтобы увидеть нужные шаги.")
        layout.addWidget(self.route)
        middle = QHBoxLayout()
        self.steps = QListWidget()
        self.steps.setObjectName("studioGuideSteps")
        self.steps.setAccessibleName("Пошаговый список инструментов")
        self.steps.setWordWrap(True)
        self.steps.setMinimumWidth(255)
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
        self.back = studio_button("Назад", lambda: self.steps.setCurrentRow(self.steps.currentRow() - 1),
                                  tip="Показать предыдущий шаг.")
        self.forward = studio_button("Далее", lambda: self.steps.setCurrentRow(self.steps.currentRow() + 1),
                                     tip="Показать следующий шаг.")
        self.jump = studio_button("Открыть инструмент", self.accept, True, tip="Закрыть подсказку и открыть нужный раздел.")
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
        self.steps.clear()
        for number, (title, _, text) in enumerate(WORKFLOWS[self.route.currentData()], 1):
            self.steps.addItem(f"{number}. {title}")
            item = self.steps.item(number - 1)
            item.setSizeHint(QSize(0, 36))
            item.setToolTip(text)
        self.steps.setCurrentRow(0)

    @property
    def destination(self):
        return WORKFLOWS[self.route.currentData()][self.steps.currentRow()][1]

    def show_step(self, index):
        if index < 0:
            return
        steps = WORKFLOWS[self.route.currentData()]
        title, section, text = steps[index]
        self.title.setText(f"Шаг {index + 1} из {len(steps)} · {title}")
        self.instructions.setText(text)
        self.hint.setText(f"Откроется вкладка «{SECTIONS[section][0]}»." if self.has_project
                          else "Сначала создайте проект. Затем откроется выбранная вкладка.")
        self.jump.setText("Открыть инструмент" if self.has_project else "Создать проект")
        self.back.setEnabled(index > 0)
        self.forward.setEnabled(index < len(steps) - 1)
