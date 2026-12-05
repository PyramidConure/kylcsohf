import json
import sqlite3
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QListView, QListWidget,
    QListWidgetItem, QPlainTextEdit, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from ..chat import DEFAULT_MODEL, KEY_NAME, ChatService, saved_models, validate_model
from ..film_scenes import SCENE_FIELDS, new_scene, place_shots, scene_for, scenes_for, shift_scene
from ..prompt_projects import PROJECTS
from ..studio import (CARD_FIELDS, DIRECTOR_STAGES, JOB_NAMES, SHOT_FIELDS, TARGETS,
                      apply_stage, continuity, cost_estimate, create_shot, find_item, generate_stage, image_rate, prompt_fields,
                      run_project_ideas, saved_ideas, shot_prompt)
from ..studio_media import (AUDIO_SUFFIXES, FILM_SIZES, IMAGE_SUFFIXES, VIDEO_SUFFIXES, export_animatic, generate_image,
                            import_media, local_quality, media_path, project_folder)
from ..studio_images import IMAGE_PROVIDERS, image_key
from ..studio_store import ASPECTS, MAX_CLIP_SECONDS, RESOLUTIONS, TRACKS, StudioStore, uid, video_track
from ..tools import import_video, probe, program
from .common import Page, Table, choices, describe, label, surface, toolbar
from .prompt_sources import IdeaDialog, PromptSourceDialog
from .screenplay import Screenplay
from .studio_guide import SECTIONS, StudioGuide
from .studio_widgets import (Inspector, MediaPreview, Timeline, choose_file, compare_images, open_media,
                             save_title_card, studio_button as button)

GROUP_NAMES = {"characters": "Персонажи", "locations": "Локации", "props": "Реквизит", "styles": "Стили"}
STATUS = {"queued": "В очереди", "running": "В работе", "done": "Готово", "failed": "Ошибка",
          "interrupted": "Прервано", "cancelled": "Отменено"}
EXPORT_NAMES = {"film": "Собрать фильм", "trailer": "Трейлер", "teaser": "Тизер", "scene": "Монтаж сцены"}
FORMATS = (("16:9 · Фильм и горизонтальное видео", "16:9"), ("9:16 · Shorts и Reels", "9:16"),
           ("1:1 · Квадратное видео", "1:1"))


def gallery(*, strip=False):
    view = QListWidget()
    view.setViewMode(QListView.ViewMode.IconMode)
    view.setMovement(QListView.Movement.Static)
    view.setResizeMode(QListView.ResizeMode.Adjust)
    view.setGridSize(QSize(152, 100))
    view.setIconSize(QSize(120, 60))
    view.setWordWrap(True)
    view.setObjectName("studioGallery")
    if strip:
        view.setWrapping(False)
        view.setFixedHeight(113)
        view.setHorizontalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return view


class Studio(Page):
    def __init__(self, window):
        super().__init__(window, "")
        self.layout.itemAt(0).widget().hide()
        self.store = StudioStore(self.db)
        self.service = ChatService(self.db, self.vault)
        self.identifier = None
        self.revision = 0
        self.state = {}
        self.working = False
        self.job_chain = False
        self.job_ids = None
        self.project_select = QComboBox()
        self.project_select.setMinimumWidth(166)
        describe(self.project_select, "Выберите проект, чтобы открыть его сцены, кадры, задачи и экспорт.", name="Видеопроект")
        self.project_select.currentIndexChanged.connect(self.guard(self.switch_project))
        top = QHBoxLayout()
        top.addWidget(self.project_select, 1)
        top.addWidget(button("+ Проект", self.guard(self.new_project), True,
                             tip="Создать фильм или короткий ролик. Здесь выбираются название, замысел и формат."))
        top.addWidget(button("Шаблоны", self.guard(self.choose_template), tip="Взять готовый бриф для нового проекта."))
        top.addWidget(button("Идеи", self.guard(self.ideas), tip="Выбрать готовую идею или получить три новых идеи через OpenAI."))
        top.addWidget(button("Промты", self.guard(self.show_prompts),
                             tip="Открыть шаблоны для сценария, кадров, звука и других этапов."))
        top.addWidget(button("По шагам", self.guard(self.show_guide), tip="Выбрать маршрут фильма или Shorts и перейти к нужному инструменту."))
        self.pro = QComboBox()
        self.pro.addItems(("Простой", "Профессиональный"))
        describe(self.pro, "Профессиональный режим показывает таймлайн и расширенные параметры промта.", name="Режим интерфейса")
        self.pro.setCurrentIndex(int(self.db.setting("studio_pro", "1") == "1"))
        self.pro.currentIndexChanged.connect(self.change_ui_mode)
        top.addWidget(self.pro)
        self.layout.addLayout(top)
        self.empty, intro = surface("studioPanel")
        intro.addWidget(label("Начните с первого ролика", "section"))
        intro.addWidget(label("Укажите название и формат. Затем добавьте свои файлы или подготовьте сценарий с ИИ."))
        intro.addLayout(toolbar(button("Создать проект", self.guard(self.new_project), True,
                                       tip="Начать с собственного названия, формата и замысла."),
                                button("Взять готовый шаблон", self.guard(self.choose_template),
                                       tip="Подставить готовые параметры брифа в новый проект.")))
        self.layout.addWidget(self.empty)
        self.empty_space = QWidget()
        self.layout.addWidget(self.empty_space, 1)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("studioTabs")
        self.sections = {}
        self.layout.addWidget(self.tabs, 1)
        self.create_overview()
        self.create_scenes()
        self.create_library()
        self.create_storyboard()
        self.create_queue()
        self.create_timeline()
        self.create_delivery()
        self.create_director_bar()
        self.change_ui_mode(save=False)

    def create_director_bar(self):
        self.director_bar, box = surface("studioPanel")
        row = QHBoxLayout()
        box.addLayout(row)
        row.addWidget(label("AI Film Director", "section"))
        self.director_status = label("", "muted")
        self.director_status.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.director_status, 1)
        self.mode = QComboBox()
        self.mode.addItems(("Ручной", "Пошаговый", "Автоматический"))
        describe(self.mode, "Ручной — задачи ждут в очереди. Пошаговый — запускается один этап. "
                 "Автоматический — готовит сценарий, карточки, раскадровку, план звука и материалы.",
                 name="Режим работы AI Film Director")
        self.mode.currentTextChanged.connect(self.guard(self.save_mode))
        row.addWidget(self.mode)
        self.director_button = button("Выбрать этап", self.guard(self.director), True,
                                      tip="Выбрать задачу ИИ или запустить весь сценарий подготовки по текущему режиму.")
        row.addWidget(self.director_button)
        self.layout.addWidget(self.director_bar)

    def add_tab(self, key):
        title, tip = SECTIONS[key]
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 6)
        layout.setSpacing(8)
        position = self.tabs.addTab(panel, f"{len(self.sections) + 1}. {title}")
        self.tabs.setTabToolTip(position, tip)
        self.sections[key] = panel
        return layout

    def create_overview(self):
        tab = self.add_tab("project")
        row = QHBoxLayout()
        row.addWidget(button("Редактировать бриф", self.guard(self.edit_brief),
                             tip="Изменить замысел, аудиторию, формат и частоту кадров фильма."))
        row.addWidget(button("Свой сценарий", self.open_script,
                             tip="Вставить или набрать свой сценарий прямо в редакторе. Можно открыть текстовый файл."))
        row.addWidget(button("Сценарий с ИИ", self.guard(self.write_script),
                             tip="Подготовить черновик сценария из брифа через OpenAI. Потребуется подтверждение запроса."))
        row.addStretch(1)
        row.addWidget(label("Модель проекта", "muted"))
        self.ai_model = QComboBox()
        describe(self.ai_model, "Выберите GPT для сценария, идей и планирования в киностудии.", name="Модель ИИ проекта")
        self.ai_model.currentIndexChanged.connect(self.guard(self.save_ai_model))
        row.addWidget(self.ai_model)
        tab.addLayout(row)
        self.project_summary = label("", "section")
        tab.addWidget(self.project_summary)
        card, guide = surface("studioPanel")
        row = QHBoxLayout()
        guide.addLayout(row)
        details = QVBoxLayout()
        self.next_title = label("", "section")
        self.next_detail = label("", "muted")
        details.addWidget(self.next_title)
        details.addWidget(self.next_detail)
        row.addLayout(details, 1)
        self.next_action = self.edit_brief
        self.next_button = button("", self.guard(lambda: self.next_action()), True,
                                  tip="Перейти к следующему шагу проекта.")
        row.addWidget(self.next_button)
        row.addWidget(button("К сценам", lambda: self.go_to_tab("scenes"), tip="Открыть список сцен и титров проекта."))
        tab.addWidget(card)
        self.documents = QTabWidget()
        self.docs = {}
        document_help = {
            "brief": "Общий замысел и требования к фильму.",
            "script": "Текст сценария, который можно редактировать и использовать при планировании сцен.",
            "sound_plan": "План реплик, музыки, эффектов и монтажа.",
            "promo": "Планы трейлера, тизера, обложки и материалы к публикации.",
            "review": "Замечания по непрерывности кадров и результаты технических проверок.",
        }
        for key, name in (("brief", "Бриф"), ("script", "Сценарий"), ("sound_plan", "Звук и монтаж"),
                          ("promo", "Трейлер и обложка"), ("review", "Проверка")):
            if key == "script":
                self.screenplay = Screenplay(self)
                page, doc = self.screenplay, self.screenplay.editor
            else:
                page = doc = QPlainTextEdit()
                doc.setReadOnly(True)
                describe(doc, document_help[key], name=name)
            self.docs[key] = doc
            position = self.documents.addTab(page, name)
            self.documents.setTabToolTip(position, document_help[key])
        tab.addWidget(self.documents, 1)
        tab.addLayout(toolbar(button("Редактировать текст", self.guard(self.edit_document),
                                     tip="Изменить документ на выбранной вкладке."),
                              button("Сверить непрерывность", self.guard(self.check_continuity),
                                     tip="Проверить связи, свет и движение между соседними кадрами по описаниям.")))

    def create_library(self):
        tab = self.add_tab("library")
        self.group = QComboBox()
        describe(self.group, "Переключить персонажей, локации, реквизит и стили.", name="Тип карточки")
        choices(self.group, ((name, key) for key, name in GROUP_NAMES.items()))
        self.group.currentIndexChanged.connect(self.refresh_cards)
        tab.addLayout(toolbar(self.group, button("+ Карточка", self.guard(lambda: self.edit_card(new=True)), True,
                                               tip="Создать карточку выбранного типа и задать её описание."),
                              button("Правка карточки", self.guard(self.edit_card), tip="Изменить паспорт выделенной карточки."),
                              button("Добавить референс", self.guard(self.import_reference),
                                     tip="Сохранить эталонное изображение для внешности, места, реквизита или стиля."),
                              button("Сравнить референсы", self.guard(self.compare_references),
                                     tip="Показать рядом два последних референса выделенной карточки.")))
        split = QSplitter()
        split.setChildrenCollapsible(False)
        self.cards = gallery()
        describe(self.cards, "Выберите карточку. Двойной щелчок открывает её для правки.", name="Карточки проекта")
        self.cards.currentItemChanged.connect(self.show_card)
        self.cards.itemDoubleClicked.connect(self.guard(self.edit_card))
        split.addWidget(self.cards)
        details = QWidget()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        self.art_preview = MediaPreview()
        describe(self.art_preview, "Последний референс выбранной карточки.", name="Референс")
        details_layout.addWidget(self.art_preview, 2)
        self.card_preview = QPlainTextEdit()
        self.card_preview.setReadOnly(True)
        describe(self.card_preview, "Детали карточки, которые переходят в промты связанных кадров.",
                 name="Паспорт выбранной карточки")
        details_layout.addWidget(self.card_preview, 1)
        split.addWidget(details)
        split.setSizes([360, 540])
        tab.addWidget(split, 1)

    def create_storyboard(self):
        tab = self.add_tab("frames")
        tab.addLayout(toolbar(button("+ Кадр", self.guard(self.add_shot), True, tip="Добавить заготовку кадра с описанием."),
                              button("Добавить файлы", self.guard(self.add_shot_files),
                                     tip="Выбрать сразу несколько фото или видео. Каждый файл становится кадром."),
                              button("Правка кадра", self.guard(self.edit_shot),
                                     tip="Изменить описание, длительность, камеру, свет и связи выделенного кадра."),
                              button("Дублировать", self.guard(self.duplicate_shot),
                                     tip="Создать копию выделенного кадра сразу после него."),
                              button("← Раньше", self.guard(lambda: self.move_shot(-1)),
                                     tip="Сдвинуть выделенный кадр на одну позицию к началу."),
                              button("Позже →", self.guard(lambda: self.move_shot(1)),
                                     tip="Сдвинуть выделенный кадр на одну позицию к концу.")))
        split = QSplitter()
        split.setChildrenCollapsible(False)
        self.shots = gallery(strip=True)
        describe(self.shots, "Выберите кадр для просмотра. Двойной щелчок открывает редактор.", name="Раскадровка")
        self.shots.currentItemChanged.connect(self.show_shot)
        self.shots.itemDoubleClicked.connect(self.guard(self.edit_shot))
        preview_panel, viewer = surface("studioPanel")
        self.frame_title = label("Предпросмотр", "section")
        self.frame_title.setTextFormat(Qt.TextFormat.PlainText)
        viewer.addWidget(self.frame_title)
        self.frame_preview = MediaPreview()
        viewer.addWidget(self.frame_preview, 1)
        self.play_shot = button("Открыть файл", self.guard(self.open_shot),
                               tip="Открыть сохранённое изображение или клип выбранного кадра.")
        viewer.addLayout(toolbar(self.play_shot, button("Варианты", self.guard(self.variants),
                                                       tip="Сравнить результаты генераций и выбрать изображение для кадра.")))
        split.addWidget(preview_panel)
        panel, right = surface("studioPanel")
        right.addWidget(label("Конструктор кадра", "section"))
        self.target = QComboBox()
        describe(self.target, "Адаптирует текст скопированного промта под выбранный сервис. Генератор выбирается отдельной кнопкой.",
                 name="Сервис для формата промта")
        self.target.addItems(TARGETS)
        self.target.currentIndexChanged.connect(self.show_shot)
        right.addWidget(self.target)
        self.shot_preview = QPlainTextEdit()
        self.shot_preview.setReadOnly(True)
        describe(self.shot_preview, "Показывает промт из настроек кадра, сцены и связанных карточек.",
                 name="Промт выбранного кадра")
        right.addWidget(self.shot_preview, 1)
        right.addLayout(toolbar(button("Правка промта", self.guard(self.copy_prompt),
                                       tip="Подправить текст и скопировать его для использования во внешнем сервисе.")))
        split.addWidget(panel)
        split.setSizes([555, 355])
        tab.addWidget(split, 1)
        row = QHBoxLayout()
        row.addWidget(label("Раскадровка", "section"), 1)
        self.scene_filter = QComboBox()
        self.scene_filter.setMinimumContentsLength(12)
        self.scene_filter.setMaximumWidth(360)
        describe(self.scene_filter, "Показать кадры одной сцены или фильма целиком.", name="Фильтр кадров по сцене")
        self.scene_filter.currentIndexChanged.connect(self.guard(self.refresh_shots))
        row.addWidget(self.scene_filter)
        tab.addLayout(row)
        tab.addWidget(self.shots)
        self.shot_tools = QWidget()
        row = QHBoxLayout(self.shot_tools)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(button("Файл для кадра", self.guard(self.import_shot),
                             tip="Прикрепить фото или клип к выбранному кадру. Порядок кадров сохраняется."))
        row.addWidget(button("Генерировать кадр", self.guard(lambda: self.prepare_image("image")), True,
                             tip="Выбрать ChatGPT или Nano Banana, задать качество и поставить запрос в очередь."))
        row.addWidget(button("Пересобрать описание", self.guard(lambda: self.queue_one("regenerate")),
                             tip="Поручить ИИ переписать описание выбранного кадра. Задача появится в очереди."))
        row.addWidget(button("Проверить кадр", self.guard(self.check_frame),
                             tip="Проверить, читается ли файл, и посмотреть размер, длительность и наличие звука."))
        row.addStretch(1)
        tab.addWidget(self.shot_tools)
        self.preview_timeline = Timeline(compact=True)
        describe(self.preview_timeline, "Нажмите на отрезок видео, чтобы выбрать кадр на раскадровке.")
        self.preview_timeline.selected.connect(self.select_shot)
        tab.addWidget(self.preview_timeline)

    def create_timeline(self):
        tab = self.add_tab("timeline")
        self.timeline = Timeline()
        describe(self.timeline, "Показывает порядок клипов и дорожки во времени. Нажмите на отрезок для выбора элемента.")
        self.timeline.selected.connect(self.select_timeline_item)
        tab.addWidget(self.timeline)
        self.track_select = QComboBox()
        self.track_select.addItems(TRACKS)
        describe(self.track_select, "Выберите дорожку для нового элемента. Порядок видео меняется в раскадровке.",
                 name="Дорожка таймлайна")
        tab.addLayout(toolbar(self.track_select, button("+ Элемент", self.guard(lambda: self.edit_clip(new=True)),
                                                       tip="Добавить реплику, музыку, эффект или субтитр на выбранную дорожку."),
                              button("Правка элемента", self.guard(self.edit_clip),
                                     tip="Установить время начала, продолжительность или текст выделенного элемента."),
                              button("Прикрепить аудио", self.guard(self.attach_audio),
                                     tip="Добавить файл звука к выделенным диалогам, музыке или эффекту."),
                              button("Убрать элемент", self.guard(self.remove_clip),
                                     tip="Снять выделенный элемент с таймлайна. Исходный файл остаётся в проекте.")))
        self.track_table = Table(("Дорожка", "Элемент", "Начало, с", "Длина, с", "Файл"), stretch=1)
        describe(self.track_table, "Выберите строку, чтобы изменить место на таймлайне, текст или аудио.", name="Элементы таймлайна")
        tab.addWidget(self.track_table, 1)

    def create_queue(self):
        tab = self.add_tab("queue")
        tab.addLayout(toolbar(button("Запустить очередь", self.guard(self.start_queue), True,
                                     tip="После подтверждения выполнить все ожидающие задачи проекта. Возможны расходы API."),
                              button("Запустить выбранную", self.guard(self.start_selected_job),
                                     tip="Выполнить только выделенную задачу после подтверждения."),
                              button("Повторить", self.guard(self.retry),
                                     tip="Вернуть прерванную, отменённую или неудавшуюся задачу в очередь."),
                              button("Снять с очереди", self.guard(self.cancel),
                                     tip="Отменить выделенную задачу, пока она ещё ожидает запуска."),
                              button("Тариф", self.guard(self.edit_rate),
                                     tip="Ввести цену кадра для расчёта стоимости задач в очереди."),
                              button("Настроить ИИ", self.window.open_chat_settings,
                                     tip="Открыть настройки API-ключей OpenAI и Gemini.")))
        self.queue = Table(("Задача", "Статус", "Результат"), stretch=2, empty="Задач пока нет.")
        describe(self.queue, "Тип задачи, генератор, состояние и результат запроса.", name="Очередь задач")
        tab.addWidget(self.queue, 1)
        self.estimate = label("", "muted")
        tab.addWidget(self.estimate)
        tab.addLayout(toolbar(button("Отменить действие", self.guard(lambda: self.undo(False)),
                                     tip="Вернуть проект к состоянию перед последней сохранённой правкой."),
                              button("Повторить действие", self.guard(lambda: self.undo(True)),
                                     tip="Вновь применить последнюю отменённую правку."),
                              button("Открыть версию", self.guard(self.restore_version),
                                     tip="После подтверждения открыть копию выбранной версии из журнала.")))
        self.history = Table(("Версия", "Изменение", "Время"), stretch=1)
        describe(self.history, "Выберите сохранённую версию. Журнал показывает дату и название изменения.", name="История версий")
        tab.addWidget(self.history, 1)

    def create_delivery(self):
        tab = self.add_tab("export")
        exports = {
            "film": "Собрать все сцены и кадры с дорожками проекта в один MP4.",
            "trailer": "Собрать MP4 из кадров, отмеченных для трейлера и тизера.",
            "teaser": "Собрать короткий MP4 из первых трёх отмеченных кадров.",
        }
        tab.addLayout(toolbar(*(button(EXPORT_NAMES[key], self.guard(lambda key=key: self.export(key)),
                                       key == "film", tip=tip) for key, tip in exports.items())))
        self.export_size = QComboBox()
        describe(self.export_size, "Выбрать разрешение готового MP4. Пропорции задаются в брифе.", name="Качество MP4")
        choices(self.export_size, RESOLUTIONS)
        self.export_size.currentIndexChanged.connect(self.guard(self.save_export_size))
        tab.addLayout(toolbar(label("Качество MP4", "muted"), self.export_size))
        tab.addLayout(toolbar(button("Сгенерировать обложку", self.guard(lambda: self.prepare_image("cover")),
                                     tip="Поставить изображение для обложки в очередь ChatGPT или Nano Banana."),
                              button("Открыть файл", self.guard(self.open_output),
                                     tip="Открыть выделенный фильм, сцену или обложку."),
                              button("Проверить файл", self.guard(self.check_output),
                                     tip="Проверить формат, качество чтения, длительность и звук готового файла."),
                              button("Материалы публикации", self.guard(self.open_promo),
                                     tip="Открыть документ проекта с заголовками, описаниями и планом обложки.")))
        tab.addLayout(toolbar(button("Передать MP4 в публикации", self.guard(self.send_to_posts),
                                     tip="Перенести выбранный фильм в черновик публикации для ручной подготовки.")))
        self.keep_audio = QCheckBox("Сохранить звук исходных клипов")
        describe(self.keep_audio, "Оставить исходный звук видео и свести его с дорожками проекта.")
        self.keep_audio.toggled.connect(self.guard(self.save_export_sound))
        tab.addWidget(self.keep_audio)
        tab.addWidget(label("FFmpeg собирает MP4 и микширует добавленные аудиодорожки. Субтитры сохраняются в отдельный SRT.",
                            "muted"))
        self.results = Table(("Материал", "Файл"), stretch=1, empty="Готовые файлы появятся здесь.")
        describe(self.results, "Список собранных видео и обложек. Выберите строку для открытия или проверки.", name="Готовые файлы")
        tab.addWidget(self.results, 1)

    def create_scenes(self):
        tab = self.add_tab("scenes")
        tab.addWidget(label("Сцены задают порядок фильма. Откройте сцену, чтобы добавить файлы или спланировать её кадры.",
                            "muted"))
        tab.addLayout(toolbar(button("+ Сцена", self.guard(lambda: self.edit_scene(new=True)), True,
                                     tip="Добавить сцену, указать акт, место действия и реплики."),
                              button("Правка сцены", self.guard(self.edit_scene),
                                     tip="Изменить описание выделенной сцены. Её кадры останутся привязаны к ней."),
                              button("↑ Раньше", self.guard(lambda: self.move_scene(-1)),
                                     tip="Поднять выделенную сцену к началу фильма вместе с её кадрами."),
                              button("Позже ↓", self.guard(lambda: self.move_scene(1)),
                                     tip="Опустить выделенную сцену ближе к финалу вместе с её кадрами."),
                              button("+ Титры", self.guard(self.add_titles),
                                     tip="Вставить текстовую заставку в начало или финал фильма.")))
        self.scene_table = Table(("Акт / глава", "Сцена", "Кадры", "Длина"), stretch=1,
                                 empty="Добавьте первую сцену фильма.")
        describe(self.scene_table, "Показывает порядок сцен, количество кадров и длительность.", name="Список сцен")
        self.scene_table.itemSelectionChanged.connect(self.update_scene_preview)
        self.scene_table.cellDoubleClicked.connect(self.guard(self.open_scene))
        tab.addWidget(self.scene_table, 1)
        self.scene_preview = QPlainTextEdit()
        self.scene_preview.setReadOnly(True)
        describe(self.scene_preview, "Бриф и реплики выбранной сцены.", name="Описание выбранной сцены")
        tab.addWidget(self.scene_preview, 1)
        tab.addLayout(toolbar(button("Открыть кадры", self.guard(self.open_scene),
                                     tip="Перейти к раскадровке с фильтром по выделенной сцене."),
                              button("Спланировать кадры с ИИ", self.guard(self.plan_scene),
                                     tip="Поставить задачу на раскадровку выбранной сцены по её брифу и сценарию."),
                              button("Собрать сцену", self.guard(self.export_scene),
                                     tip="Экспортировать только выбранную сцену вместе с её частью звуковых дорожек.")))
        tab.addWidget(label("При переносе сцен проверьте позиции дорожек, добавленных на таймлайн.", "muted"))

    def change_ui_mode(self, _index=0, *, save=True):
        professional = self.pro.currentIndex() == 1
        self.tabs.setTabVisible(self.tabs.indexOf(self.sections["timeline"]), professional)
        self.target.setVisible(professional)
        self.update_preview_timeline()
        if save:
            self.db.settings({"studio_pro": "1" if professional else "0"})

    def update_preview_timeline(self):
        roomy = self.height() >= 690
        self.preview_timeline.setVisible(self.pro.currentIndex() == 1 and roomy)
        self.shots.setFixedHeight(113 if roomy else 92)
        self.shots.setGridSize(QSize(152, 100 if roomy else 79))
        self.shots.setIconSize(QSize(120, 60 if roomy else 46))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "preview_timeline"):
            self.update_preview_timeline()

    def refresh(self):
        self.flush_script()
        projects = self.store.projects()
        preferred = self.identifier or self.db.setting("studio_active")
        selected = next((p["id"] for p in projects if str(p["id"]) == str(preferred)), None)
        if selected is None and projects:
            selected = projects[0]["id"]
        choices(self.project_select, ((p["title"], p["id"]) for p in projects), selected, first="Выберите проект")
        self.project_select.blockSignals(True)
        self.project_select.setCurrentIndex(max(0, self.project_select.findData(selected)))
        self.project_select.blockSignals(False)
        self.load_project(selected)

    def switch_project(self):
        if self.working:
            return
        try:
            self.flush_script()
        except (OSError, ValueError, sqlite3.Error):
            blocked = self.project_select.blockSignals(True)
            self.project_select.setCurrentIndex(self.project_select.findData(self.identifier))
            self.project_select.blockSignals(blocked)
            raise
        self.load_project(self.project_select.currentData())
        self.db.settings({"studio_active": str(self.identifier or "")})

    def load_project(self, identifier):
        self.identifier = identifier
        self.tabs.setVisible(identifier is not None)
        self.director_bar.setVisible(identifier is not None)
        self.empty.setVisible(identifier is None)
        self.empty_space.setVisible(identifier is None)
        self.director_button.setEnabled(identifier is not None)
        if identifier is None:
            self.state = {}
            return
        self.revision, self.state = self.store.project(identifier)
        state = self.state
        chosen = self.db.setting(f"studio_model/{identifier}", self.db.setting("chat_model", DEFAULT_MODEL))
        choices(self.ai_model, ((model, model) for model in saved_models(self.db)), selected=chosen)
        self.mode.blockSignals(True)
        self.mode.setCurrentText(state["mode"])
        self.mode.blockSignals(False)
        self.director_button.setText("Запустить авторежим" if state["mode"] == "Автоматический" else "Выбрать этап")
        size = next(title for title, value in RESOLUTIONS if value == state.get("resolution", "HD"))
        self.project_summary.setText(f"{state['title']}  ·  {state['aspect']}  ·  {size}  ·  {state['fps']} кадр/с")
        self.docs["brief"].setPlainText("\n\n".join(f"{key.capitalize()}\n{value}" for key, value in state["brief"].items()))
        self.screenplay.load(state["script"])
        for key in ("sound_plan", "promo", "review"):
            self.docs[key].setPlainText(state.get(key, ""))
        self.refresh_cards()
        self.refresh_scenes()
        self.refresh_shots()
        self.refresh_timeline()
        self.refresh_queue()
        self.keep_audio.blockSignals(True)
        self.keep_audio.setChecked(state.get("keep_clip_audio", False))
        self.keep_audio.blockSignals(False)
        choices(self.export_size, RESOLUTIONS, state.get("resolution", "HD"))
        self.refresh_outputs()
        self.update_next_step()

    def refresh_outputs(self, selected=None):
        state = self.state
        rows = ((file, ("Обложка" if file in state["covers"] else
                        EXPORT_NAMES.get(file.split("-", 1)[0], "Монтаж"), file))
                for file in state["covers"] + state["exports"])
        self.results.fill(rows, selected=selected)

    def save_export_sound(self):
        self.save(self.state | {"keep_clip_audio": self.keep_audio.isChecked()}, "Настроен звук при экспорте")

    def save_export_size(self):
        self.save(self.state | {"resolution": self.export_size.currentData()}, "Изменено качество экспорта")

    def show_guide(self):
        route = "short" if self.state.get("aspect") == "9:16" else "film"
        guide = StudioGuide(self, self.db.setting("studio_guide_route", route), self.identifier is not None)
        result = guide.exec()
        workflow = guide.route.currentData()
        destination = guide.destination
        guide.deleteLater()
        self.db.settings({"studio_guide_route": workflow})
        if result == QDialog.DialogCode.Accepted:
            if self.identifier is None:
                preferred = "9:16" if workflow == "short" else "16:9"
                if self.new_project({"формат и длительность": preferred}) is None:
                    return
            self.go_to_tab(destination)

    def write_script(self):
        self.flush_script()
        if not self.state["brief"].get("замысел", "").strip():
            self.window.notice("Укажите замысел фильма в брифе.")
            self.edit_brief()
            return
        if not self.vault.get(KEY_NAME):
            self.window.open_chat_settings()
            self.window.notice("Сохраните OpenAI API-ключ и вернитесь к сценарию.")
            return
        message = f"Подготовить черновик сценария из брифа через {self.current_model()}? " \
                  "Запрос расходует баланс вашего API-проекта."
        if self.state["script"].strip():
            message += " Новый сценарий заменит текущий в редакторе. Прежний текст будет доступен в истории версий."
        if self.window.confirm("Сценарий с ИИ", message):
            self.open_script()
            self.run_next(self.enqueue(("script",), show_queue=False))

    def open_script(self):
        self.go_to_tab("project")
        self.documents.setCurrentWidget(self.screenplay)
        self.screenplay.editor.setFocus()

    def flush_script(self):
        text = self.screenplay.changed_text()
        if self.identifier is None or text is None:
            return
        self.store.save(self.identifier, self.revision, self.state | {"script": text}, "Сохранён сценарий")
        self.revision, self.state = self.store.project(self.identifier)
        self.screenplay.load(text)
        self.refresh_queue()

    def save_ai_model(self):
        if self.identifier is not None:
            self.db.settings({f"studio_model/{self.identifier}": validate_model(self.ai_model.currentText())})

    def go_to_tab(self, key):
        if key == "timeline" and self.pro.currentIndex() == 0:
            self.pro.setCurrentIndex(1)
        self.tabs.setCurrentWidget(self.sections[key])

    def update_next_step(self):
        shots = self.state["shots"]
        missing = [shot for shot in shots if not self.preview_file(shot["clip"] or shot["active"])]
        if missing:
            step = ("Подготовьте медиа для кадров", f"Файл нужен для {len(missing)} из {len(shots)} кадров. "
                    "Выберите кадр и импортируйте файл или добавьте изображение в очередь.",
                    "Открыть кадр", lambda: self.go_to_shot(missing[0]["id"]))
        elif any(self.preview_file(name) for name in self.state["exports"]):
            step = ("Готовые материалы проекта", "Откройте последний экспорт или создайте из него черновик публикации.",
                    "Готовые файлы", lambda: self.go_to_tab("export"))
        elif shots:
            step = ("Соберите первый монтаж", "Кадры готовы. Можно добавить звук и субтитры или сразу собрать MP4.",
                    "К экспорту", lambda: self.go_to_tab("export"))
        else:
            step = ("Соберите раскадровку", "Свои фото и клипы можно добавить сразу. "
                    "Для фильма с ИИ укажите замысел в брифе и выберите этап в AI Film Director.",
                    "Добавить файлы", self.add_shot_files)
        title, detail, action, self.next_action = step
        self.next_title.setText(title)
        self.next_detail.setText(detail)
        self.next_button.setText(action)
        describe(self.next_button, detail)

    def go_to_shot(self, identifier):
        self.go_to_tab("frames")
        self.scene_filter.setCurrentIndex(0)
        self.select_shot(identifier)

    def save(self, state, action, *, restoring_version=False):
        state = state | {"undo": self.state["undo"]}
        if not restoring_version:
            state = state | {"script": self.screenplay.editor.toPlainText()}
        self.store.save(self.identifier, self.revision, state, action)
        self.screenplay.load(state["script"])
        self.refresh()
        self.window.notice(action)

    def new_project(self, brief=None, default=""):
        self.flush_script()
        details = dict(brief or {})
        form = Inspector(self, "Новый видеопроект", save_text="Создать проект")
        form.resize(560, 340)
        form.text("title", "Название", default)
        form.text("замысел", "Замысел для сценария (по желанию)", details.get("замысел", ""), multiline=True)
        format_input = QComboBox()
        hint = details.get("формат и длительность", "")
        initial = next((value for value in ASPECTS if value in hint), "16:9")
        choices(format_input, FORMATS, initial)
        form.field("Формат", format_input, "16:9 подходит для фильма. Для Shorts и Reels выберите вертикальный 9:16.")
        if form.exec() != QDialog.DialogCode.Accepted:
            return None
        values = form.values()
        chosen = format_input.currentData()
        details["формат и длительность"] = hint if hint and initial == chosen else chosen
        details["замысел"] = values["замысел"]
        self.identifier = self.store.create(values["title"], details, resolution="1080p")
        self.db.settings({"studio_active": str(self.identifier)})
        self.refresh()
        self.go_to_tab("project")
        return self.identifier

    def choose_template(self):
        picker = PromptSourceDialog(self, "Шаблоны видеопроектов", PROJECTS)
        if picker.exec() == QDialog.DialogCode.Accepted:
            choice = picker.selected_source
            self.new_project(choice.fields, choice.title)
        picker.deleteLater()

    def select_project(self, identifier):
        self.project_select.setCurrentIndex(self.project_select.findData(identifier))

    def show_prompts(self):
        self.flush_script()
        self.window.navigate("chat")
        chat = self.window.page("chat")
        if chat.preparation_open:
            chat.show_registration(False)
        chat.show_prompts(True)
        if chat.prompts_open:
            chat.prompt_library.load_studio_projects(self.identifier)
            chat.prompt_library.fill_from_context()

    def active_project(self):
        if self.identifier is None:
            active = self.db.setting("studio_active")
            return int(active) if active.isdigit() else None
        return self.identifier

    def edit_brief(self):
        form = Inspector(self, "Бриф проекта")
        state = deepcopy(self.state)
        form.text("title", "Название", state["title"])
        aspect = QComboBox()
        aspect.addItems(ASPECTS)
        aspect.setCurrentText(state["aspect"])
        form.field("Пропорции", aspect, "Соотношение ширины и высоты кадров и итогового MP4.")
        form.number("fps", "Частота кадров", state["fps"], 12, 60)
        for name in ("замысел", "цель и аудитория", "формат и длительность", "визуальный стиль",
                     "ресурсы и ограничения", "язык речи"):
            form.text(name, name.capitalize(), state["brief"].get(name, ""), multiline=True)
        if form.exec() == QDialog.DialogCode.Accepted:
            values = form.values()
            title = values.pop("title")[:120]
            if not title:
                raise ValueError("Укажите название проекта.")
            state.update(title=title, aspect=aspect.currentText(), fps=int(values.pop("fps")))
            state["brief"].update(values)
            self.save(state, "Обновлён бриф проекта")

    def edit_document(self):
        key = tuple(self.docs)[self.documents.currentIndex()]
        if key == "brief":
            self.edit_brief()
            return
        if key == "script":
            self.open_script()
            return
        form = Inspector(self, self.documents.tabText(self.documents.currentIndex()))
        form.text(key, "Текст", self.state[key], multiline=True)
        form.widgets[key].setFixedHeight(380)
        if form.exec() == QDialog.DialogCode.Accepted:
            self.save(self.state | form.values(), "Обновлён текст проекта")

    def ideas(self):
        self.flush_script()
        identifier = self.identifier
        model = self.current_model()
        topic = self.state.get("brief", {}).get("замысел", "")
        picker = IdeaDialog(self, model, topic,
                            lambda text: run_project_ideas(self.store, self.service, identifier, model, text),
                            configured=bool(self.vault.get(KEY_NAME)), generated=saved_ideas(self.state))
        if picker.exec() == QDialog.DialogCode.Accepted:
            choice = picker.selected_source
            if identifier is None:
                self.new_project(choice.fields, choice.title)
            else:
                self.refresh()
                state = self.state
                brief = state["brief"]
                merged = dict(brief)
                if picker.replace_brief.isChecked():
                    merged = dict(choice.fields)
                else:
                    for field, value in choice.fields.items():
                        if not merged.get(field, "").strip():
                            merged[field] = value
                self.save(state | {"brief": merged}, f"Подставлена идея «{choice.title}»")
        elif picker.result() == IdeaDialog.SETTINGS:
            self.window.open_chat_settings()
        elif identifier is not None:
            self.refresh()
        picker.deleteLater()

    def fill_gallery(self, widget, rows, preview_key, title):
        selected = self.item_id(widget)
        widget.blockSignals(True)
        widget.clear()
        found = None
        for number, row in enumerate(rows, 1):
            item = QListWidgetItem(title(number, row), widget)
            item.setData(Qt.ItemDataRole.UserRole, row["id"])
            item.setToolTip(item.text())
            if path := row.get(preview_key):
                try:
                    item.setIcon(QIcon(str(media_path(self.folder(), path))))
                except ValueError:
                    pass
            if row["id"] == selected:
                found = item
        widget.setCurrentItem(found or widget.item(0))
        widget.blockSignals(False)

    @staticmethod
    def item_id(widget):
        item = widget.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh_cards(self):
        if not self.state:
            return
        self.fill_gallery(self.cards, self.state[self.group.currentData()], "reference",
                          lambda _i, row: row["name"] + (" · Lock" if row["locked"] else ""))
        self.show_card()

    def show_card(self):
        identifier = self.item_id(self.cards)
        if identifier is None or not self.state:
            self.card_preview.clear()
            self.art_preview.show_file(None, "Выберите карточку")
            return
        group = self.group.currentData()
        card = find_item(self.state[group], identifier)
        self.art_preview.show_file(self.preview_file(card.get("reference")), "Референс пока не добавлен")
        lines = [f"{caption}\n{card[key]}" for key, caption in CARD_FIELDS[group].items() if card.get(key)]
        if group == "characters":
            lines.append("Character Lock включён" if card["locked"] else "Character Lock выключен")
        if card.get("reference"):
            lines.append(f"Референсы · {len(card.get('references', [card['reference']]))}")
        self.card_preview.setPlainText("\n\n".join(lines))

    def edit_card(self, *, new=False):
        state = deepcopy(self.state)
        group = self.group.currentData()
        row = {"id": uid(), "reference": "", "locked": False} if new else find_item(state[group], self.item_id(self.cards))
        form = Inspector(self, GROUP_NAMES[group])
        for key, caption in CARD_FIELDS[group].items():
            form.text(key, caption, row.get(key, ""), multiline=key not in {"name"})
        if group == "characters":
            form.toggle("locked", "Character Lock: использовать паспорт и референс в кадрах", row["locked"])
        if form.exec() == QDialog.DialogCode.Accepted:
            values = form.values()
            if not values["name"]:
                raise ValueError("Укажите название карточки.")
            row.update(values)
            if new:
                state[group].append(row)
            self.save(state, f"Сохранена карточка «{row['name']}»")

    def folder(self):
        return project_folder(self.db, self.identifier)

    def refresh_scenes(self, selected=None):
        scenes = scenes_for(self.state)
        shots = {}
        for shot in self.state["shots"]:
            shots.setdefault(shot["scene"], []).append(shot["seconds"])
        self.scene_table.fill(
            ((scene["id"], (scene["act"], scene["name"], len(shots.get(scene["name"], [])),
                            f"{sum(shots.get(scene['name'], [])):g} с")) for scene in scenes), selected=selected)
        choices(self.scene_filter, ((row["name"], row["id"]) for row in scenes), first="Все сцены")
        self.update_scene_preview()

    def update_scene_preview(self):
        identifier = self.scene_table.selected()
        if identifier is None:
            self.scene_preview.setPlainText("Выберите сцену, чтобы увидеть её описание и диалоги.")
            return
        scene = scene_for(self.state, identifier)
        self.scene_preview.setPlainText("\n\n".join(f"{label}\n{scene[key]}" for key, label in SCENE_FIELDS.items()
                                                   if scene[key]))

    def edit_scene(self, *, new=False):
        state = deepcopy(self.state)
        state["scenes"] = scenes_for(state)
        row = new_scene("") if new else scene_for(state, self.scene_table.selected())
        form = Inspector(self, "Новая сцена" if new else "Редактирование сцены")
        for key, caption in SCENE_FIELDS.items():
            form.text(key, caption, row[key], multiline=key in {"purpose", "dialogue"})
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        values = form.values()
        name = values["name"]
        if not name or any(other["id"] != row["id"] and other["name"].casefold() == name.casefold()
                           for other in state["scenes"]):
            raise ValueError("Укажите уникальное название сцены.")
        if new:
            state["scenes"].append(row)
        else:
            for shot in state["shots"]:
                if shot["scene"] == row["name"]:
                    shot["scene"] = name
        row.update(values)
        self.save(state, f"Сохранена сцена «{name}»")
        self.refresh_scenes(row["id"])

    def move_scene(self, step):
        state = deepcopy(self.state)
        if shift_scene(state, self.scene_table.selected(), step):
            self.save(state, "Изменён порядок сцен фильма")

    def add_titles(self):
        form = Inspector(self, "Титры фильма", save_text="Добавить титры")
        form.resize(560, 390)
        placement = QComboBox()
        placement.addItems(("В начало фильма", "В конец фильма"))
        form.field("Размещение", placement, "Вставить титры перед первой сценой или после последней.")
        form.text("text", "Текст на экране", self.state["title"], multiline=True)
        form.number("seconds", "Длительность, с", 5, 1, 120)
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        values = form.values()
        text = values["text"]
        if not text or len(text) > 1600:
            raise ValueError("Введите текст титров длиной до 1600 знаков.")
        name = f"titles-{uid()}.png"
        path = self.folder() / name
        width, height = FILM_SIZES["1080p"][self.state["aspect"]]
        save_title_card(path, width, height, text)
        state = deepcopy(self.state)
        state["scenes"] = scenes_for(state)
        opening = placement.currentIndex() == 0
        caption = "Начальные титры" if opening else "Финальные титры"
        existing = {row["name"].casefold() for row in state["scenes"]}
        title = caption
        for index in range(2, len(existing) + 2):
            if title.casefold() not in existing:
                break
            title = f"{caption} {index}"
        scene = new_scene(title)
        shot = create_shot(title) | {"scene": title, "seconds": values["seconds"], "active": name,
                                    "variants": [name], "description": text}
        state["scenes"].insert(0 if opening else len(state["scenes"]), scene)
        state["shots"].insert(0 if opening else len(state["shots"]), shot)
        if opening:
            for clip in state["clips"]:
                clip["start"] = round(clip["start"] + shot["seconds"], 3)
        self.save(state, title)
        self.refresh_scenes(scene["id"])

    def open_scene(self):
        scene = scene_for(self.state, self.scene_table.selected())
        self.scene_filter.setCurrentIndex(self.scene_filter.findData(scene["id"]))
        self.go_to_tab("frames")

    def plan_scene(self):
        scene = scene_for(self.state, self.scene_table.selected())
        if not scene["purpose"] and not scene["dialogue"] and not self.state["script"].strip():
            raise ValueError("Добавьте описание сцены, диалоги или общий сценарий.")
        self.enqueue(("scene_shots",), options={"scene": scene["id"]})
        self.go_to_tab("queue")

    def export_scene(self):
        scene = scene_for(self.state, self.scene_table.selected())
        self.export("scene", scene_name=scene["name"])

    def import_reference(self):
        state = deepcopy(self.state)
        row = find_item(state[self.group.currentData()], self.item_id(self.cards))
        if path := choose_file(self, "Референс персонажа, локации, предмета или стиля", IMAGE_SUFFIXES):
            existing = row.get("references", [row["reference"]] if row["reference"] else [])
            if len(existing) >= 8:
                raise ValueError("В карточке можно хранить до восьми референсов.")
            reference = import_media(self.folder(), path, IMAGE_SUFFIXES)
            row["reference"] = reference
            row["references"] = [*existing, reference]
            self.save(state, f"Добавлен референс «{row['name']}»")

    def compare_references(self):
        card = find_item(self.state[self.group.currentData()], self.item_id(self.cards))
        refs = card.get("references", [])
        if len(refs) < 2:
            raise ValueError("Добавьте два референса или больше, чтобы сравнить.")
        compare_images(self, self.folder(), refs[-2:])

    def refresh_shots(self):
        scene = self.scene_filter.currentData()
        shots = self.state["shots"]
        rows = [shot for shot in shots if shot["scene"] == scene_for(self.state, scene)["name"]] if scene else shots
        self.fill_gallery(self.shots, rows, "active",
                          lambda i, shot: f"{i:02} · {shot['name']}\n{shot['seconds']:g} с")
        self.show_shot()

    def selected_shot(self, state=None):
        return find_item((state or self.state)["shots"], self.item_id(self.shots))

    def select_shot(self, identifier):
        for index in range(self.shots.count()):
            item = self.shots.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == identifier:
                self.shots.setCurrentItem(item)
                break

    def select_timeline_item(self, identifier):
        for row in range(self.track_table.rowCount()):
            if self.track_table.item(row, 0).data(Qt.ItemDataRole.UserRole) == identifier:
                self.track_table.selectRow(row)
                break

    def preview_file(self, name):
        if name:
            try:
                return media_path(self.folder(), name)
            except ValueError:
                return None
        return None

    def open_shot(self):
        shot = self.selected_shot()
        open_media(self.folder(), shot["clip"] or shot["active"])

    def show_shot(self):
        selected = bool(self.state and self.item_id(self.shots) is not None)
        if hasattr(self, "shot_tools"):
            self.shot_tools.setEnabled(selected)
        if not selected:
            self.shot_preview.setPlainText("Добавьте кадр или откройте результат режиссёра.")
            self.frame_title.setText("Предпросмотр")
            self.frame_preview.show_file(None, "Выберите кадр")
            self.play_shot.setEnabled(False)
            return
        shot = self.selected_shot()
        self.frame_title.setText(f"{shot['name']}  ·  {shot['seconds']:g} с")
        message = "Клип готов к просмотру" if shot["clip"] else "Заготовка кадра"
        self.frame_preview.show_file(self.preview_file(shot["active"]), message)
        self.play_shot.setEnabled(bool(self.preview_file(shot["clip"] or shot["active"])))
        prompt, negative = shot_prompt(self.state, shot, self.target.currentText())
        self.shot_preview.setPlainText(prompt + (f"\n\nNegative prompt\n{negative}" if negative else ""))

    def add_shot(self):
        self.edit_shot(new=True)

    def edit_shot(self, *, new=False):
        state = deepcopy(self.state)
        shot = create_shot() if new else self.selected_shot(state)
        form = Inspector(self, "Конструктор кадра")
        professional = self.pro.currentIndex() == 1
        scene_input = QComboBox()
        scene = self.scene_filter.currentData() if new else None
        names = scenes_for(state)
        preferred = scene_for(state, scene)["name"] if scene else shot["scene"]
        choices(scene_input, ((row["name"], row["name"]) for row in names), preferred, first="Без сцены")
        form.field("Сцена", scene_input, "Назначить кадр выбранной сцене фильма.")
        for key, caption in SHOT_FIELDS.items():
            if key != "scene" and (professional or key in {"name", "description", "motion", "prompt"}):
                form.text(key, caption, shot[key], multiline=key in {"description", "continuity", "prompt"})
        form.number("seconds", "Длительность, с", shot["seconds"], 0.1, MAX_CLIP_SECONDS)
        form.toggle("trailer", "Включать в трейлер и тизер", shot["trailer"])
        for key, caption in GROUP_NAMES.items():
            form.links(key, caption, state[key], shot[key])
        if form.exec() == QDialog.DialogCode.Accepted:
            values = form.values()
            if not values["name"]:
                raise ValueError("Укажите название кадра.")
            shot.update(values)
            name = scene_input.currentData() or ""
            if not new and name != shot["scene"]:
                state["shots"].remove(shot)
            if shot not in state["shots"]:
                place_shots(state, [shot], name)
            self.save(state, f"Сохранён кадр «{shot['name']}»")

    def move_shot(self, delta):
        state = deepcopy(self.state)
        shot = self.selected_shot(state)
        index = state["shots"].index(shot)
        visible = [i for i, row in enumerate(state["shots"])
                   if not self.scene_filter.currentData() or row["scene"] == shot["scene"]]
        adjacent = visible.index(index) + delta
        if 0 <= adjacent < len(visible):
            other = visible[adjacent]
            state["shots"][index], state["shots"][other] = state["shots"][other], shot
            self.save(state, "Изменён порядок кадров")

    def duplicate_shot(self):
        state = deepcopy(self.state)
        shot = self.selected_shot(state)
        copy = deepcopy(shot)
        copy.update(id=uid(), name=f"{shot['name']} · копия")
        state["shots"].insert(state["shots"].index(shot) + 1, copy)
        self.save(state, "Создана копия кадра")

    def add_shot_files(self):
        self.flush_script()
        extensions = IMAGE_SUFFIXES | VIDEO_SUFFIXES
        patterns = " ".join(f"*{suffix}" for suffix in sorted(extensions))
        files, _ = QFileDialog.getOpenFileNames(self, "Добавить фото и клипы в раскадровку", "",
                                                f"Фото и видео ({patterns})")
        if not files:
            return
        directory, folder = self.db.setting("ffmpeg"), self.folder()
        program(directory, "ffprobe.exe")
        state = deepcopy(self.state)
        revision, identifier = self.revision, self.identifier
        selection = self.scene_filter.currentData()
        scene = scene_for(state, selection)["name"] if selection else ""

        def append_shots():
            added, errors, imported = [], [], []
            try:
                for file in map(Path, files):
                    try:
                        if file.suffix.lower() not in extensions:
                            raise ValueError("Формат файла не поддерживается.")
                        meta = probe(file, directory)
                        name = import_media(folder, file, extensions)
                    except (OSError, ValueError) as error:
                        errors.append(f"{file.name} — {error}")
                        continue
                    added.append(name)
                    shot = create_shot(file.stem[:120])
                    if file.suffix.lower() in VIDEO_SUFFIXES:
                        shot.update(clip=name, seconds=max(0.1, min(MAX_CLIP_SECONDS, round(meta["seconds"] or 5.0, 3))))
                    else:
                        shot.update(active=name, variants=[name])
                    imported.append(shot)
                if added:
                    place_shots(state, imported, scene)
                    self.store.save(identifier, revision, state, f"Добавлены файлы в раскадровку · {len(added)}")
            except Exception:
                for name in added:
                    (folder / name).unlink(missing_ok=True)
                raise
            return len(added), errors

        def finish(result):
            added, errors = result
            self.refresh()
            self.go_to_tab("frames")
            self.window.notice(f"Добавлено кадров: {added} из {len(files)}.")
            if errors:
                self.window.info("Результат добавления файлов", "\n".join(errors[:12]))

        self.window.job("Добавление кадров", append_shots, finish)

    def import_shot(self):
        self.flush_script()
        state = deepcopy(self.state)
        shot = self.selected_shot(state)
        path = choose_file(self, "Изображение или клип", IMAGE_SUFFIXES | VIDEO_SUFFIXES)
        if path is None:
            return
        directory, folder = self.db.setting("ffmpeg"), self.folder()

        def verify():
            name = import_media(folder, path, IMAGE_SUFFIXES | VIDEO_SUFFIXES)
            try:
                report = local_quality(folder / name, directory, state["aspect"])
            except (OSError, ValueError):
                (folder / name).unlink(missing_ok=True)
                raise
            return name, report

        def finish(result):
            name, report = result
            if path.suffix.lower() in IMAGE_SUFFIXES:
                shot["variants"].append(name)
                shot["active"] = name
                shot["clip"] = ""
            else:
                shot["clip"] = name
            shot["quality"] = report
            self.save(state, f"Импортировано медиа кадра «{shot['name']}»")
            self.window.notice(report)

        self.window.job("Проверка медиа кадра", verify, finish)

    def variants(self):
        state = deepcopy(self.state)
        shot = self.selected_shot(state)
        images = shot["variants"]
        if not images:
            if shot["clip"]:
                open_media(self.folder(), shot["clip"])
                return
            raise ValueError("Добавьте изображение или клип.")
        sources = shot.get("variant_sources", {})
        items = [f"Вариант {i+1} · {sources[name]}" if name in sources else f"Вариант {i+1}"
                 for i, name in enumerate(images)]
        options = [*items, "Сравнить два последних"] if len(images) > 1 else items
        selected, ok = QInputDialog.getItem(self, "Варианты кадра", "Открыть или выбрать", options,
                                            images.index(shot["active"]) if shot["active"] in images else 0, False)
        if ok and selected not in items:
            compare_images(self, self.folder(), images[-2:])
        elif ok:
            shot["active"] = images[items.index(selected)]
            shot["clip"] = ""
            open_media(self.folder(), shot["active"])
            self.save(state, f"Выбран вариант кадра «{shot['name']}»")

    def copy_prompt(self):
        self.selected_shot()
        text, ok = QInputDialog.getMultiLineText(self, "Адаптированный промт", "Уточните вариант перед копированием",
                                                 self.shot_preview.toPlainText())
        if ok and text.strip():
            QGuiApplication.clipboard().setText(text)
            self.window.notice("Промт скопирован.")

    def save_mode(self):
        if self.state and self.mode.currentText() != self.state["mode"]:
            self.save(self.state | {"mode": self.mode.currentText()}, "Изменён режим режиссёра")

    def refresh_timeline(self):
        spans = [*video_track(self.state), *self.state["clips"]]
        self.timeline.spans = spans
        self.timeline.update()
        self.preview_timeline.spans = spans
        self.preview_timeline.update()
        self.track_table.fill((row["id"], (row["track"], row["name"], f"{row['start']:g}", f"{row['seconds']:g}",
                                          "Есть" if row.get("file") else "—")) for row in spans)

    def edit_clip(self, *, new=False):
        state = deepcopy(self.state)
        identifier = self.track_table.selected()
        if not new and any(row["id"] == identifier for row in state["shots"]):
            row = find_item(state["shots"], identifier)
            form = Inspector(self, "Длительность видео")
            form.number("seconds", "Длительность, с", row["seconds"], 0.1, MAX_CLIP_SECONDS)
        else:
            row = {"id": uid(), "name": "", "track": self.track_select.currentText(),
                   "start": 0.0, "seconds": 2.0, "text": "", "file": ""} if new else find_item(state["clips"], identifier)
            form = Inspector(self, row["track"])
            form.text("name", "Название", row["name"])
            form.number("start", "Начало, с", row["start"], 0, MAX_CLIP_SECONDS)
            form.number("seconds", "Длительность, с", row["seconds"], .1, MAX_CLIP_SECONDS)
            form.text("text", "Реплика, субтитр или заметка", row["text"], multiline=True)
        if form.exec() == QDialog.DialogCode.Accepted:
            row.update(form.values())
            if new:
                row["name"] = row["name"] or row["track"]
                state["clips"].append(row)
            self.save(state, "Обновлён таймлайн")

    def attach_audio(self):
        state = deepcopy(self.state)
        row = find_item(state["clips"], self.track_table.selected())
        if row["track"] == "Субтитры":
            raise ValueError("Для субтитров используйте текст элемента.")
        if path := choose_file(self, "Аудио для дорожки", AUDIO_SUFFIXES):
            row["file"] = import_media(self.folder(), path, AUDIO_SUFFIXES)
            self.save(state, "Добавлен звук на таймлайн")

    def remove_clip(self):
        state = deepcopy(self.state)
        row = find_item(state["clips"], self.track_table.selected())
        state["clips"].remove(row)
        self.save(state, "Убран элемент таймлайна")

    def check_continuity(self):
        notes = continuity(self.state)
        text = "\n".join(f"• {line}" for line in notes) if notes else "По параметрам и связям явных расхождений нет."
        self.save(self.state | {"review": text}, "Проверены связи и параметры кадров")
        self.documents.setCurrentWidget(self.docs["review"])

    def refresh_queue(self):
        jobs = self.store.jobs(self.identifier)
        def display(job):
            name = JOB_NAMES[job["kind"]]
            if job["kind"] in {"image", "cover"}:
                options = json.loads(job["payload"])
                name += f" · {IMAGE_PROVIDERS[options.get('provider') or 'openai']}"
            return job["id"], (name, STATUS[job["state"]], job["detail"])
        self.queue.fill(display(job) for job in jobs)
        self.history.fill((r["revision"], (r["revision"], r["action"], datetime.fromisoformat(r["stamp"]).astimezone()
                           .strftime("%d.%m %H:%M"))) for r in self.store.versions(self.identifier))
        priced, unknown, cost = cost_estimate(self.state, jobs)
        estimate = [f"Оценка {priced} изображений · {cost:.4f} {self.state['currency']}" if priced else ""]
        if unknown:
            estimate.append(f"Без указанного тарифа · {unknown}")
        self.estimate.setText("   ·   ".join(filter(None, estimate)) or "Тариф можно указать для каждого генератора и качества.")
        stage_names = ("Сценарий", "Паспорта", "Кадры", "Звук", "Материалы")
        self.director_status.setText("   ·   ".join(
            ("● " if ready else "○ ") + name for name, ready in zip(stage_names, (
                self.state["script"], any(self.state[key] for key in CARD_FIELDS), self.state["shots"],
                self.state["sound_plan"], self.state["promo"],
            ))))

    def edit_rate(self):
        form = Inspector(self, "Цена изображения")
        form.resize(560, 440)
        rates = dict(self.state.get("image_rates", {}))
        for provider, title in IMAGE_PROVIDERS.items():
            for label, resolution in RESOLUTIONS:
                key = f"{provider}/{resolution}"
                form.text(key, f"{title} · {label}", rates.get(key, ""),
                          tip="Цена одного изображения этого сервиса в выбранном качестве. Пустое поле оставляет цену неизвестной.")
        form.text("rate", "OpenAI · ранее поставленные задачи", self.state["rate"],
                  tip="Сумма за изображение для задач OpenAI, добавленных до появления выбора генератора.")
        form.text("currency", "Валюта", self.state["currency"])
        if form.exec() == QDialog.DialogCode.Accepted:
            details = form.values()
            currency = details.pop("currency")
            if not currency:
                raise ValueError("Укажите валюту.")
            if any(value and image_rate(value) is None for value in details.values()):
                raise ValueError("Введите неотрицательную цену. Десятичную часть отделите точкой.")
            state = self.state | {"rate": details.pop("rate"), "image_rates": details, "currency": currency}
            self.save(state, "Обновлён тариф изображений")

    def director(self):
        self.flush_script()
        mode = self.state["mode"]
        if mode == "Автоматический":
            if not self.state["brief"].get("замысел", "").strip():
                raise ValueError("Укажите замысел в брифе перед запуском AI Film Director.")
            self.require_key()
            message = "Запустить пять текстовых этапов через OpenAI? Запросы расходуют баланс вашего API-проекта."
            if self.state["script"].strip():
                message += " Первый этап заменит текущий сценарий. Его прежнюю версию можно открыть в истории."
            if not self.window.confirm("AI Film Director", message):
                return
            self.start_queue(self.enqueue(DIRECTOR_STAGES), confirmed=True)
            return
        names = {JOB_NAMES[stage]: stage for stage in (*DIRECTOR_STAGES, "review")}
        title, ok = QInputDialog.getItem(self, "AI Film Director", "Выберите этап", list(names), 0, False)
        if ok:
            if mode == "Пошаговый":
                self.require_key()
            ids = self.enqueue((names[title],))
            if mode == "Пошаговый":
                self.run_next(ids)

    def queue_one(self, kind):
        shot = self.selected_shot()["id"] if kind in {"image", "regenerate"} else None
        self.enqueue((kind,), shot)

    def prepare_image(self, kind):
        shot = self.selected_shot() if kind == "image" else None
        prompt = shot_prompt(self.state, shot, "OpenAI GPT Image")[0] if shot else (
            f"Создай обложку фильма «{self.state['title']}» в формате {self.state['aspect']}.\n"
            f"{self.state['brief'].get('замысел', '')}\n{self.state['promo']}")
        form = Inspector(self, "Кадр из проекта" if shot else "Обложка фильма", save_text="Добавить в очередь")
        providers = QComboBox()
        choices(providers, ((label, key) for key, label in IMAGE_PROVIDERS.items()), self.db.setting("studio_image_provider"))
        form.field("Генератор", providers, "Выберите ChatGPT для OpenAI или Nano Banana для Google. Нужен ключ выбранного сервиса.")
        resolution = QComboBox()
        choices(resolution, RESOLUTIONS, self.state.get("resolution", "HD"))
        form.field("Качество кадра", resolution, "Разрешение этого изображения. Может влиять на стоимость генерации.")
        form.text("prompt", "Промт", prompt, multiline=True)
        form.widgets["prompt"].setMinimumHeight(190)
        if form.exec() == QDialog.DialogCode.Accepted:
            provider = providers.currentData()
            self.db.settings({"studio_image_provider": provider})
            self.enqueue((kind,), shot["id"] if shot else None,
                         options={"provider": provider, "resolution": resolution.currentData(),
                                  "prompt": form.values()["prompt"]})
            self.go_to_tab("queue")

    def enqueue(self, kinds, target=None, *, show_queue=True, options=None):
        model = validate_model(self.current_model())
        payload = {"model": model, "shot": target, **(options or {})}
        ids = self.store.enqueue(self.identifier, [(kind, payload) for kind in kinds])
        self.refresh_queue()
        if show_queue and (self.state["mode"] == "Ручной" or target is not None):
            self.go_to_tab("queue")
        self.window.notice("Задача добавлена в очередь студии.")
        return ids

    def current_model(self):
        if self.identifier is not None and self.ai_model.currentText():
            return self.ai_model.currentText()
        return self.db.setting("chat_model", DEFAULT_MODEL)

    def require_key(self):
        if not self.vault.get(KEY_NAME):
            raise ValueError("Добавьте OpenAI API-ключ в настройках ИИ-чата. Очередь сохранена.")

    def start_selected_job(self):
        identifier = self.queue.selected()
        if identifier is None:
            raise ValueError("Выберите задачу в очереди.")
        self.start_queue([identifier])

    def start_queue(self, job_ids=None, *, confirmed=False):
        jobs = [job for job in self.store.jobs(self.identifier) if job["state"] == "queued" and
                (job_ids is None or job["id"] in job_ids)]
        if not jobs:
            self.window.notice("Ожидающих задач в проекте нет.")
            return
        for job in jobs:
            if job["kind"] in {"image", "cover"}:
                image_key(self.vault, json.loads(job["payload"]).get("provider"))
            else:
                self.require_key()
        if not confirmed:
            message = ("Запросы расходуют баланс выбранных сервисов. Промт и связанные "
                       "референсы передаются в сервис, выбранный для задачи.")
            if self.state["script"].strip() and any(job["kind"] == "script" for job in jobs):
                message += " В очереди есть замена сценария. Прежняя версия останется в истории."
            if not self.window.confirm("Запуск очереди", message + " Запустить очередь?"):
                return
        self.job_chain = True
        self.job_ids = job_ids
        self.run_next(job_ids)

    def run_next(self, job_ids=None):
        if self.working or self.window.worker:
            return
        self.flush_script()
        job = self.store.claim(self.identifier, job_ids)
        self.refresh_queue()
        if job is None:
            self.job_chain = False
            self.window.notice("В очереди нет ожидающих задач.")
            return
        identifier = self.identifier
        state, revision = deepcopy(self.state), self.revision
        self.working = True

        def execute():
            kind = job["kind"]
            try:
                payload = json.loads(job["payload"])
                target = find_item(state["shots"], payload["shot"]) if payload.get("shot") else None
                if kind in {"image", "cover"}:
                    directory = self.db.setting("ffmpeg")
                    for executable in ("ffmpeg.exe", "ffprobe.exe"):
                        program(directory, executable)
                    folder = project_folder(self.db, identifier)
                    provider = payload.get("provider")
                    file = generate_image(self.service, folder, state, target, provider=provider,
                                          resolution=payload.get("resolution"), custom_prompt=payload.get("prompt", ""))
                    report = local_quality(folder / file, directory, state["aspect"])
                    if kind == "image":
                        target["variants"].append(file)
                        target.setdefault("variant_sources", {})[file] = IMAGE_PROVIDERS[provider or "openai"]
                        if not target["active"] and not target["clip"]:
                            target["active"] = file
                            target["quality"] = report
                    else:
                        state["covers"].append(file)
                        state["review"] = report
                    result = state
                elif kind == "ideas":
                    ideas = self.service.generate_ideas(payload["model"], payload["topic"],
                                                        prompt_fields(state) | payload.get("brief", {}))
                    result = state | {"ideas": [vars(item) for item in ideas]}
                elif kind == "scene_shots":
                    target = scene_for(state, payload["scene"])
                    generated = generate_stage(self.service, kind, payload["model"], state, target)
                    result = apply_stage(state, kind, generated, target["id"])
                else:
                    generated = generate_stage(self.service, kind, payload["model"], state, target)
                    result = apply_stage(state, kind, generated, payload["shot"])
                self.store.complete(job, revision, result, f"Готово · {JOB_NAMES[kind]}")
            except Exception as error:
                reason = str(error) if isinstance(error, (ValueError, OSError)) else "Не удалось выполнить этап."
                self.store.fail(job["id"], reason)
                raise ValueError(reason) from None

        self.window.job(JOB_NAMES[job["kind"]], execute, self.queue_done, error=self.queue_error)

    def queue_done(self, _result):
        self.working = False
        self.refresh()
        if self.job_chain:
            QTimer.singleShot(0, lambda: self.window.guard(lambda: self.run_next(self.job_ids)))

    def queue_error(self):
        self.working = False
        self.job_chain = False
        self.refresh()

    def retry(self):
        self.store.requeue(self.queue.selected())
        self.refresh_queue()

    def cancel(self):
        self.store.cancel(self.queue.selected())
        self.refresh_queue()

    def undo(self, redo):
        self.flush_script()
        self.store.undo(self.identifier, redo=redo)
        self.refresh()

    def restore_version(self):
        self.flush_script()
        selected = self.history.selected()
        if selected is None:
            raise ValueError("Выберите версию проекта.")
        if self.window.confirm("Версия проекта", "Открыть эту версию как текущую? Нынешняя версия останется в истории."):
            previous = self.store.snapshot(self.identifier, selected)
            self.save(previous, f"Восстановлена версия {selected}", restoring_version=True)

    def export(self, subset, *, scene_name=None):
        self.flush_script()
        state, revision, identifier = deepcopy(self.state), self.revision, self.identifier
        folder = self.folder()
        directory = self.db.setting("ffmpeg")

        def render():
            file = export_animatic(folder, state, directory, subset=subset, scene_name=scene_name)
            state["exports"].append(file)
            self.store.save(identifier, revision, state, f"Экспорт · {EXPORT_NAMES[subset]}")
            return file

        def finish(name):
            self.refresh()
            self.go_to_tab("export")
            self.refresh_outputs(selected=name)
            self.window.notice("MP4 готов. Нажмите «Открыть файл» для просмотра.")

        self.window.job(EXPORT_NAMES[subset], render, finish)

    def output_file(self):
        file = self.results.selected()
        if not file:
            raise ValueError("Выберите материал.")
        return file

    def open_output(self):
        open_media(self.folder(), self.output_file())

    def send_to_posts(self):
        file = media_path(self.folder(), self.output_file())
        if file.suffix.lower() != ".mp4":
            raise ValueError("Для черновика публикации выберите MP4.")
        directory = self.db.setting("ffmpeg")
        def add_to_catalog():
            saved = self.db.get("SELECT id FROM videos WHERE path=?", str(file))
            return saved["id"] if saved else import_video(self.db, file, directory)

        self.window.job("Добавление ролика в каталог", add_to_catalog, self.window.new_post)

    def check_output(self):
        file = media_path(self.folder(), self.output_file())
        directory, aspect = self.db.setting("ffmpeg"), self.state["aspect"]
        self.window.job("Техническая проверка", lambda: local_quality(file, directory, aspect), self.save_quality)

    def check_frame(self):
        shot = self.selected_shot()
        file = media_path(self.folder(), shot["clip"] or shot["active"])
        directory, aspect = self.db.setting("ffmpeg"), self.state["aspect"]
        def finish(result):
            self.save_quality(f"{shot['name']}\n{result}")
        self.window.job("Проверка кадра", lambda: local_quality(file, directory, aspect), finish)

    def save_quality(self, result):
        self.save(self.state | {"review": result}, "Проверен медиафайл")
        self.window.info("Техническая проверка", result)

    def open_promo(self):
        self.go_to_tab("project")
        self.documents.setCurrentWidget(self.docs["promo"])
