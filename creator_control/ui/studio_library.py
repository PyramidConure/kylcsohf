"""Asset browser for the cards and references used by the film project."""

from copy import deepcopy
from html import escape

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QSplitter, QStackedWidget,
    QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from ..studio import CARD_FIELDS, GROUP_NAMES, find_item, reference_files
from ..studio_media import IMAGE_SUFFIXES, imported_reference_files, media_path
from ..studio_store import uid
from .character_image import character_image_request, saved_image_choices
from .character_tool import CardPrompts, CharacterTool
from .common import Table, button, describe, label, surface, toolbar
from .studio_widgets import Inspector, MediaPreview, choose_reference_files, compare_images, image_icon

CARD_LABELS = {"characters": "Персонаж", "locations": "Локация", "props": "Предмет", "styles": "Стиль"}
GROUP_HELP = {
    "characters": "Сохраните внешность, одежду и другие детали героя, которые должны повторяться в кадрах.",
    "locations": "Зафиксируйте пространство, свет и ориентиры, которые помогают узнавать место в разных сценах.",
    "props": "Опишите важные предметы фильма и приложите их изображения.",
    "styles": "Соберите палитру, фактуру и визуальные правила для связанных кадров.",
}
ID = Qt.ItemDataRole.UserRole
IMAGE_CARD_GROUPS = {"characters", "locations"}


def matches(card, field_names, terms):
    if not terms:
        return True
    content = " ".join(card.get(key, "") for key in field_names).casefold()
    return all(term in content for term in terms)


class CardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(140, 62)

    def paint(self, painter, option, index):
        painter.save()
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        name = styled.text
        icon = index.data(Qt.ItemDataRole.DecorationRole) or QIcon()
        styled.text, styled.icon = "", QIcon()
        styled.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, styled, painter, styled.widget)
        rect = styled.rect.adjusted(9, 6, -9, -6)
        tile = QRect(rect.left(), rect.center().y() - 21, 43, 43)
        if icon.isNull():
            painter.setBrush(styled.palette.alternateBase())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(tile, 7, 7)
            painter.setPen(styled.palette.text().color())
            painter.drawText(tile, Qt.AlignmentFlag.AlignCenter, name[:2].upper())
        else:
            icon.paint(painter, tile)
        body = rect.adjusted(54, 0, 0, 0)
        painter.setPen(styled.palette.text().color())
        bold = QFont(styled.font)
        bold.setWeight(QFont.Weight.DemiBold)
        painter.setFont(bold)
        metrics = painter.fontMetrics()
        painter.drawText(body.left(), body.top() + 18, metrics.elidedText(name, Qt.TextElideMode.ElideRight, body.width()))
        painter.setFont(styled.font)
        painter.setPen(styled.palette.placeholderText().color())
        meta = index.data(Qt.ItemDataRole.StatusTipRole) or ""
        painter.drawText(body.left(), body.top() + 37,
                         painter.fontMetrics().elidedText(meta, Qt.TextElideMode.ElideRight, body.width()))
        painter.restore()


class StudioLibrary(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.group = "characters"
        self.project = None
        self.selection = {}
        self.folder = None
        self.card = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        categories = QHBoxLayout()
        self.categories = QButtonGroup(self)
        self.groups = {}
        for key, title in GROUP_NAMES.items():
            control = button(title, lambda _checked, group=key: self.select_group(group), tip=GROUP_HELP[key])
            control.setObjectName("libraryCategory")
            control.setCheckable(True)
            self.categories.addButton(control)
            self.groups[key] = control
            categories.addWidget(control)
        self.groups[self.group].setChecked(True)
        categories.addStretch(1)
        categories.addWidget(button("+ Карточка", studio.guard(lambda: self.edit_card(new=True)), True,
                                    tip="Создать карточку в выбранной категории."))
        layout.addLayout(categories)

        split = QSplitter()
        split.setChildrenCollapsible(False)
        catalog, left = surface("studioPanel")
        catalog.setMinimumWidth(210)
        self.search = describe(QLineEdit(), "Поиск по названию и полям паспорта в выбранной категории.",
                               name="Поиск по карточкам")
        self.search.setPlaceholderText("Поиск по карточкам")
        self.search.setClearButtonEnabled(True)
        left.addWidget(self.search)
        self.count = label("", "muted")
        left.addWidget(self.count)
        self.cards = describe(QListWidget(), "Выберите карточку. Двойной щелчок открывает её для правки.",
                              name="Карточки проекта")
        self.cards.setObjectName("libraryCards")
        self.cards.setItemDelegate(CardDelegate(self.cards))
        self.cards.setUniformItemSizes(True)
        self.cards.setSpacing(2)
        left.addWidget(self.cards, 1)
        self.list_empty = label("", "muted")
        self.list_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addWidget(self.list_empty, 1)
        split.addWidget(catalog)

        detail, right = surface("studioPanel")
        self.detail_stack = QStackedWidget()
        right.addWidget(self.detail_stack)
        empty = QWidget()
        empty.setObjectName("libraryPage")
        intro = QVBoxLayout(empty)
        intro.setContentsMargins(10, 4, 10, 4)
        intro.addStretch(1)
        self.empty_title = label("", "libraryTitle")
        self.empty_note = label("", "muted")
        intro.addWidget(self.empty_title)
        intro.addWidget(self.empty_note)
        intro.addStretch(1)
        self.detail_stack.addWidget(empty)
        self.create_details()
        split.addWidget(detail)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        split.setSizes([280, 620])
        layout.addWidget(split, 1)

        self.cards.currentItemChanged.connect(self.update_card)
        self.cards.itemDoubleClicked.connect(studio.guard(self.edit_card))
        self.search.textChanged.connect(self.refresh)

    def create_details(self):
        panel = QWidget()
        panel.setObjectName("libraryPage")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        identity = QHBoxLayout()
        name = QVBoxLayout()
        name.setSpacing(2)
        self.card_name = label("", "libraryTitle")
        self.card_meta = label("", "muted")
        name.addWidget(self.card_name)
        name.addWidget(self.card_meta)
        identity.addLayout(name, 1)
        self.location_image = button("Изображение локации", self.studio.guard(self.generate_reference), True,
                                     tip="Создать изображение из описания, промта или нескольких референсов.")
        identity.addWidget(self.location_image)
        identity.addWidget(button("Правка карточки", self.studio.guard(self.edit_card),
                                  tip="Изменить паспорт выделенной карточки."))
        layout.addLayout(identity)
        self.detail_tabs = QTabWidget()
        self.detail_tabs.setObjectName("libraryTabs")
        layout.addWidget(self.detail_tabs, 1)
        self.passport = describe(QTextBrowser(), "Поля, которые добавляются в промты связанных кадров.",
                                 name="Паспорт карточки")
        self.passport.setObjectName("libraryPassport")
        passport_panel = QWidget()
        passport_row = QHBoxLayout(passport_panel)
        passport_row.setContentsMargins(0, 9, 0, 0)
        passport_row.addWidget(self.passport, 3)
        self.cover = describe(MediaPreview(), "Основной референс карточки. Другие ракурсы доступны на вкладке «Референсы».",
                              name="Основной референс")
        self.cover.setMinimumWidth(128)
        passport_row.addWidget(self.cover, 2)
        self.detail_tabs.addTab(passport_panel, "Паспорт")
        self.create_references()
        self.create_links()
        self.prompts = CardPrompts()
        self.prompts.changed.connect(self.save_prompts)
        self.prompt_ref = button("Референс по промту", self.studio.guard(self.generate_prompt_reference),
                                 tip="Подготовить изображение с учётом описания и выбранного промта.")
        self.to_chat = button("В черновик чата", self.studio.guard(self.send_prompt_to_chat),
                              tip="Добавить выбранный промт к тексту в ИИ-чате.")
        self.prompts.layout().addLayout(toolbar(self.prompt_ref, self.to_chat))
        self.prompts.list.currentRowChanged.connect(self.update_prompt_actions)
        self.detail_tabs.addTab(self.prompts, "Промты")
        for index, tip in enumerate((
                "Прочитать описание и производственные параметры карточки.",
                "Просмотреть и упорядочить изображения, используемые как референсы.",
                "Посмотреть кадры, которые используют карточку, и изменить привязки.",
                "Добавить, отредактировать или скопировать промты карточки.")):
            self.detail_tabs.setTabToolTip(index, tip)
        self.detail_stack.addWidget(panel)

    def create_references(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.art_preview = describe(MediaPreview(), "Предпросмотр выделенного изображения.", name="Предпросмотр референса")
        layout.addWidget(self.art_preview, 1)
        self.refs = describe(QListWidget(), "Щёлкните миниатюру, чтобы просмотреть изображение.", name="Референсы карточки")
        self.refs.setObjectName("libraryCards")
        self.refs.setViewMode(QListWidget.ViewMode.IconMode)
        self.refs.setMovement(QListWidget.Movement.Static)
        self.refs.setFlow(QListWidget.Flow.LeftToRight)
        self.refs.setWrapping(False)
        self.refs.setGridSize(QSize(107, 69))
        self.refs.setIconSize(QSize(82, 44))
        self.refs.setFixedHeight(86)
        self.refs.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.refs.currentItemChanged.connect(self.update_reference)
        layout.addWidget(self.refs)
        guard = self.studio.guard
        self.add_ref = button("+ Референсы", guard(self.import_references), True,
                              tip="Выбрать сразу несколько изображений для карточки.")
        self.make_primary = button("Сделать основным", guard(self.set_primary),
                                   tip="Использовать выбранный референс как обложку карточки и первым при передаче в генератор.")
        self.compare = button("Сравнить", guard(self.compare_references),
                              tip="Показать выбранный референс рядом с основным или следующим доступным.")
        self.remove_ref = button("Убрать", guard(self.remove_reference),
                                 tip="Снять привязку изображения к карточке. Действие доступно для отмены в истории.")
        layout.addLayout(toolbar(self.add_ref, self.make_primary, self.compare, self.remove_ref))
        self.generate_ref = button("Создать изображение с ИИ", guard(self.generate_reference),
                                   tip="Выбрать паспорт, изображение или промт и добавить запрос в очередь.")
        self.edit_ref = button("Изменить по тексту", guard(lambda: self.generate_reference(source="reference")),
                               tip="Выбрать референсы и ввести правки. Новый вариант сохранится в карточке.")
        layout.addLayout(toolbar(self.generate_ref, self.edit_ref))
        self.detail_tabs.addTab(panel, "Референсы")

    def create_links(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.linked = describe(Table(("Кадр", "Сцена"), stretch=0, empty="Эта карточка пока не привязана к кадрам."),
                               "Дважды щёлкните строку, чтобы открыть кадр.", name="Связанные кадры")
        self.linked.cellDoubleClicked.connect(self.studio.guard(self.open_link))
        layout.addWidget(self.linked, 1)
        self.attach = button("Связать с кадрами", self.studio.guard(self.attach_to_shots), True,
                             tip="Выбрать кадры, в промтах которых должна использоваться карточка.")
        self.open_frame = button("Открыть кадр", self.studio.guard(self.open_link),
                                 tip="Перейти к выбранному кадру в раскадровке.")
        self.linked.itemSelectionChanged.connect(lambda: self.open_frame.setEnabled(self.linked.selected() is not None))
        layout.addLayout(toolbar(self.attach, self.open_frame))
        self.detail_tabs.addTab(panel, "Кадры")

    def select_group(self, key):
        self.group = key
        self.groups[key].setChecked(True)
        self.refresh()

    def select_character(self, identifier):
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.selection["characters"] = identifier
        self.select_group("characters")
        self.detail_tabs.setCurrentIndex(0)

    def selected_id(self):
        item = self.cards.currentItem()
        return item.data(ID) if item else None

    def path(self, name):
        if self.folder and name:
            try:
                return media_path(self.folder, name)
            except ValueError:
                pass
        return None

    def refresh(self):
        state = self.studio.state
        project = self.studio.identifier
        if project != self.project:
            self.project = project
            self.selection.clear()
            self.detail_tabs.setCurrentIndex(0)
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self.folder = self.studio.folder() if project is not None else None
        for key, title in GROUP_NAMES.items():
            self.groups[key].setText(f"{title} · {len(state.get(key, []))}")
        source = state.get(self.group, [])
        terms = self.search.text().casefold().split()
        rows = [card for card in source if matches(card, CARD_FIELDS[self.group], terms)]
        counts = {}
        for shot in state.get("shots", []):
            for identifier in shot.get(self.group, []):
                counts[identifier] = counts.get(identifier, 0) + 1
        self.count.setText(f"Карточки · {len(rows)} из {len(source)}" if terms else f"Карточки · {len(source)}")
        selected = self.selection.get(self.group)
        self.cards.blockSignals(True)
        self.cards.clear()
        for card in rows:
            item = QListWidgetItem(card["name"], self.cards)
            item.setData(ID, card["id"])
            refs = reference_files(card)
            count = counts.get(card["id"], 0)
            item.setData(Qt.ItemDataRole.StatusTipRole, f"Реф. {len(refs)}  ·  Кадры {count}")
            item.setToolTip(f"{card['name']}\nРеференсы · {len(refs)}\nКадры · {count}")
            for name in refs:
                icon = image_icon(self.path(name), 62)
                if not icon.isNull():
                    item.setIcon(icon)
                    break
            if card["id"] == selected:
                self.cards.setCurrentItem(item)
        if self.cards.currentItem() is None and rows:
            self.cards.setCurrentRow(0)
        self.cards.blockSignals(False)
        self.cards.setVisible(bool(rows))
        self.list_empty.setVisible(not rows)
        self.list_empty.setText("Ничего не найдено" if terms else "Карточек пока нет")
        self.update_card()

    def update_card(self):
        identifier = self.selected_id()
        previous = self.card["id"] if self.card else None
        self.card = None
        if identifier is None:
            self.detail_stack.setCurrentIndex(0)
            self.empty_title.setText("Уточните запрос" if self.search.text().strip() else "Добавьте первую карточку")
            self.empty_note.setText("Поиск учитывает название и текст паспорта. Очистите поле, чтобы увидеть всю категорию."
                                    if self.search.text().strip() else GROUP_HELP[self.group])
            return
        self.detail_stack.setCurrentIndex(1)
        self.selection[self.group] = identifier
        self.card = card = find_item(self.studio.state[self.group], identifier)
        self.location_image.setVisible(self.group == "locations")
        self.card_name.setText(card["name"])
        self.card_meta.setText(CARD_LABELS[self.group] + (
            "  ·  Character Lock включён" if card.get("locked") else "  ·  Character Lock выключен")
            if self.group == "characters" else CARD_LABELS[self.group])
        fields = [f"<p><b>{escape(caption)}</b><br>{'<br>'.join(escape(card[key]).splitlines())}</p>"
                  for key, caption in CARD_FIELDS[self.group].items()
                  if key != "name" and card.get(key)]
        if fields:
            self.passport.setHtml("".join(fields))
        else:
            self.passport.setPlainText("Заполните паспорт кнопкой «Правка карточки».")
        reference = next((path for name in reference_files(card) if (path := self.path(name))), None)
        self.cover.setVisible(reference is not None)
        self.cover.show_file(reference, "Файл референса недоступен")
        self.refresh_references(self.selected_reference() if previous == identifier else None)
        shots = [(shot["id"], (shot["name"], shot["scene"] or "Без сцены"))
                 for shot in self.studio.state["shots"] if identifier in shot.get(self.group, [])]
        self.detail_tabs.setTabText(2, f"Кадры · {len(shots)}")
        self.linked.fill(shots)
        self.open_frame.setEnabled(self.linked.selected() is not None)
        self.attach.setEnabled(bool(self.studio.state["shots"]))
        self.detail_tabs.setTabVisible(3, self.group in IMAGE_CARD_GROUPS)
        prompts = card.get("prompts", [])
        self.prompts.set_group(self.group)
        self.prompts.load(prompts, self.prompts.list.currentRow() if previous == identifier else 0)
        self.detail_tabs.setTabText(3, f"Промты · {len(prompts)}")
        self.update_prompt_actions()

    def save_prompts(self, rows):
        identifier = self.selected_id()
        if self.group not in IMAGE_CARD_GROUPS or identifier is None:
            return
        state = deepcopy(self.studio.state)
        card = find_item(state[self.group], identifier)
        card["prompts"] = rows
        self.studio.window.guard(lambda: self.studio.save(state, f"Обновлены промты · {card['name']}"))
        self.update_card()

    def update_prompt_actions(self, *_):
        selected = bool(self.prompts.selected_text())
        self.to_chat.setEnabled(selected)
        self.prompt_ref.setEnabled(selected and bool(self.card))

    def send_prompt_to_chat(self):
        chat = self.studio.window.page("chat")
        if chat.busy:
            raise ValueError("Дождитесь ответа ИИ-чата, чтобы вставить промт в черновик.")
        text = self.prompts.selected_text()
        if text:
            self.studio.window.navigate("chat")
            if chat.preparation_open:
                chat.show_registration(False)
            chat.insert_prompt(text)

    def generate_prompt_reference(self):
        text = self.prompts.selected_text()
        if text:
            self.generate_reference(source="prompt", prompt=text)

    def generate_reference(self, *, source="passport", prompt=""):
        if self.group not in IMAGE_CARD_GROUPS or not self.card:
            return
        location = self.group == "locations"
        references = saved_image_choices(self.folder, self.card)
        options = character_image_request(self, self.studio.db, self.studio.state, self.card, references, source=source,
                                          vault=self.studio.vault, group=self.group,
                                          immediate="run" if location else False,
                                          selected_reference=self.selected_reference(), saved_prompt=prompt)
        if options is not None:
            self.studio.db.settings({"studio_image_provider": options["provider"]})
            if location:
                jobs = self.studio.enqueue(("location_reference",), show_queue=False,
                                           options=options | {"location": self.card["id"]})
                self.detail_tabs.setCurrentIndex(1)
                self.studio.start_queue(jobs, confirmed=True)
            else:
                self.studio.enqueue(("character_reference",), options=options | {"character": self.card["id"]})
                self.studio.go_to_tab("queue")

    def selected_reference(self):
        item = self.refs.currentItem()
        return item.data(ID) if item else None

    def refresh_references(self, selected=None):
        refs = reference_files(self.card)
        primary = self.card.get("reference") or next(iter(refs), None)
        self.detail_tabs.setTabText(1, f"Референсы · {len(refs)}")
        self.refs.blockSignals(True)
        self.refs.clear()
        for number, name in enumerate(refs, 1):
            item = QListWidgetItem("Основной" if name == primary else f"Референс {number}", self.refs)
            item.setData(ID, name)
            icon = image_icon(self.path(name))
            item.setIcon(icon)
            caption = self.card.get("reference_labels", {}).get(name, item.text())
            item.setToolTip(caption if not icon.isNull() else "Файл референса недоступен")
            if name == (selected if selected in refs else primary):
                self.refs.setCurrentItem(item)
        self.refs.blockSignals(False)
        self.refs.setVisible(bool(refs))
        self.generate_ref.setVisible(self.group in IMAGE_CARD_GROUPS)
        self.edit_ref.setVisible(self.group in IMAGE_CARD_GROUPS)
        self.update_reference()

    def update_reference(self):
        name = self.selected_reference()
        path = self.path(name) if name else None
        self.art_preview.show_file(path, "Файл референса недоступен" if name else "Добавьте изображение для этой карточки")
        primary = self.card.get("reference") if self.card else None
        self.make_primary.setEnabled(bool(path and name != primary))
        self.remove_ref.setEnabled(bool(name))
        refs = reference_files(self.card) if self.card else []
        self.edit_ref.setEnabled(bool(path))
        self.compare.setEnabled(bool(path and any(other != name and self.path(other) for other in refs)))

    def edit_card(self, *, new=False):
        group = self.group
        if new and group == "characters":
            dialog = CharacterTool(self, self.studio.store, self.studio.identifier,
                                   lambda _identifier: self.studio.flush_script(), service=self.studio.service,
                                   fixed_project=True)
            try:
                dialog.exec()
                if dialog.result_card:
                    project, card = dialog.result_card
                    self.studio.open_characters(project, card["id"])
                    self.studio.window.notice(f"Персонаж «{card['name']}» сохранён.")
            finally:
                dialog.deleteLater()
            return
        state = deepcopy(self.studio.state)
        card = {"id": uid(), "reference": "", "locked": False} if new else find_item(state[group], self.selected_id())
        form = Inspector(self, f"{'Создать карточку' if new else 'Правка карточки'} · {CARD_LABELS[group]}")
        for key, caption in CARD_FIELDS[group].items():
            form.text(key, caption, card.get(key, ""), multiline=key != "name")
        if group == "characters":
            form.toggle("locked", "Character Lock · передавать референсы в генератор", card.get("locked", False))
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        values = form.values()
        if not values["name"]:
            raise ValueError("Укажите название карточки.")
        name = values["name"].casefold()
        if (new or name != card["name"].casefold()) and any(
                item["id"] != card["id"] and item["name"].casefold() == name for item in state[group]):
            raise ValueError("Карточка с таким названием уже есть в этой категории.")
        card.update(values)
        if new:
            state[group].append(card)
            self.search.clear()
        self.selection[group] = card["id"]
        self.studio.save(state, f"Сохранена карточка «{card['name']}»")
        if new:
            self.detail_tabs.setCurrentIndex(0)

    def change_references(self, refs, primary, action):
        state = deepcopy(self.studio.state)
        card = find_item(state[self.group], self.selected_id())
        card.update(references=refs, reference=primary)
        self.studio.save(state, f"{action} · {card['name']}")

    def import_references(self):
        chosen = list(dict.fromkeys(choose_reference_files(self)))
        if not chosen:
            return
        sources = [path for path in chosen if path.suffix.lower() in IMAGE_SUFFIXES and not image_icon(path).isNull()]
        if not sources:
            raise ValueError("Не удалось прочитать изображение. Выберите исправный PNG, JPEG или WebP.")
        self.studio.flush_script()
        state = deepcopy(self.studio.state)
        card = find_item(state[self.group], self.selected_id())
        refs = reference_files(card)
        with imported_reference_files(self.folder, sources) as added:
            card.update(references=[*refs, *added], reference=refs[0] if refs else added[0])
            card.setdefault("reference_labels", {}).update({name: path.name for name, path in zip(added, sources)})
            self.studio.store.save(self.studio.identifier, self.studio.revision, state,
                                   f"Добавлены референсы · {card['name']} · {len(added)}")
        self.studio.refresh()
        self.refresh_references(added[0])
        note = f"Добавлено: {len(added)} · Всего в карточке: {len(card['references'])}"
        if skipped := len(chosen) - len(added):
            note += f" · Не удалось прочитать: {skipped}"
        self.studio.window.notice(note)

    def set_primary(self):
        name = self.selected_reference()
        if name and self.path(name):
            self.change_references(reference_files(self.card), name, "Изменён основной референс")

    def remove_reference(self):
        name = self.selected_reference()
        if not name or not self.studio.window.confirm("Убрать референс", "Убрать выбранное изображение из карточки?"):
            return
        refs = [file for file in reference_files(self.card) if file != name]
        primary = next((file for file in refs if self.path(file)), next(iter(refs), ""))
        self.change_references(refs, primary, "Убран референс")

    def compare_references(self):
        current = self.selected_reference()
        other = next((name for name in reference_files(self.card) if name != current and self.path(name)), None)
        if current and other:
            compare_images(self, self.folder, [other, current])

    def attach_to_shots(self):
        state = deepcopy(self.studio.state)
        card_id = self.selected_id()
        choices = [{"id": shot["id"], "name": f"{number:02} · {shot['name']} · {shot['scene'] or 'Без сцены'}"}
                   for number, shot in enumerate(state["shots"], 1)]
        attached = [shot["id"] for shot in state["shots"] if card_id in shot.get(self.group, [])]
        form = Inspector(self, f"Связать с кадрами · {self.card['name']}")
        form.resize(560, 390)
        form.links("shots", "Кадры фильма", choices, attached)
        form.widgets["shots"].setFixedHeight(240)
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        selected = set(form.values()["shots"])
        if selected == set(attached):
            return
        for shot in state["shots"]:
            links = shot.setdefault(self.group, [])
            if shot["id"] in selected and card_id not in links:
                links.append(card_id)
            elif shot["id"] not in selected and card_id in links:
                links.remove(card_id)
        self.studio.save(state, f"Обновлены связи карточки «{self.card['name']}»")

    def open_link(self):
        identifier = self.linked.selected()
        if identifier:
            self.studio.go_to_shot(identifier)
