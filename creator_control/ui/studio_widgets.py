from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QImage, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget,
)

from ..studio_images import IMAGE_PROVIDERS
from ..studio_media import media_path
from ..studio_store import RESOLUTIONS, TRACKS
from .common import button, choices, describe, label

FIELD_HELP = {
    "title": "Название для списка проектов и экспорта.",
    "замысел": "Коротко опишите историю, главного героя и то, что должно измениться к финалу.",
    "цель и аудитория": "Для кого фильм и что зритель должен понять или почувствовать.",
    "формат и длительность": "Желаемая продолжительность и формат. Пропорции фактического файла задаются отдельно.",
    "визуальный стиль": "Запишите общую палитру, степень реализма и настроение, чтобы использовать их в кадрах.",
    "ресурсы и ограничения": "Опишите доступные материалы, бюджет, срок и ограничения для генерации.",
    "язык речи": "Язык диалогов, дикторского текста и субтитров.",
    "name": "Короткое имя, по которому удобно находить элемент.",
    "act": "Акт или глава, к которой относится сцена.",
    "location": "Место и время действия для раскадровки и связности соседних кадров.",
    "purpose": "Опишите действие и результат сцены. Эти данные получает ИИ при планировании кадров.",
    "dialogue": "Реплики персонажей и кто их произносит.",
    "description": "Содержание кадра или паспорт карточки. Чем конкретнее детали, тем понятнее промт.",
    "look": "Внешний вид, материалы и отличительные детали.",
    "angles": "Ракурсы, по которым генератору проще сохранить сходство.",
    "emotions": "Типичные эмоции и выражения лица.",
    "wardrobe": "Одежда, цвета и аксессуары, которые должны повторяться.",
    "voice": "Тембр, темп и манера речи для подготовки озвучки.",
    "locked": "Добавляет детали персонажа в промт и передаёт связанные референсы выбранному генератору.",
    "camera": "Крупность и позиция камеры. Например, средний план на уровне глаз.",
    "lens": "Фокусное расстояние или характер объектива. Например, 35 мм для более широкого плана.",
    "angle": "Направление взгляда камеры. Например, сверху вниз или с уровня пола.",
    "light": "Источник, направление, цвет и мягкость света.",
    "motion": "Куда и как движутся герои, камера или объекты.",
    "continuity": "Детали, которые должны совпасть в соседних кадрах. Например, одежда или положение предмета.",
    "prompt": "Инструкция для генератора. Укажите важное действие, композицию и детали изображения.",
    "seconds": "Сколько секунд элемент занимает на таймлайне и в готовом видео.",
    "start": "Положение начала элемента в секундах от начала фильма.",
    "fps": "Число кадров за секунду, которое используется при экспорте фильма.",
    "trailer": "Включает этот кадр в список для сборки трейлера и тизера.",
    "text": "Текст, который нужен на этом этапе. Например, реплика или строка для титров.",
    "currency": "Обозначение валюты для оценки стоимости очереди.",
}


def studio_button(text, callback, primary=False, *, tip):
    return button(text, callback, primary, tip=tip)


class Inspector(QDialog):
    def __init__(self, parent, title, *, save_text="Сохранить"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(640, 590)
        self.widgets = {}
        layout = QVBoxLayout(self)
        self.content = QWidget()
        self.form = QFormLayout(self.content)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.content)
        layout.addWidget(scroll, 1)
        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(studio_button("Отмена", self.reject, tip="Закрыть форму без сохранения изменений."))
        self.save_button = studio_button(save_text, self.accept, True, tip="Применить заполненные параметры.")
        actions.addWidget(self.save_button)
        layout.addLayout(actions)

    def field(self, caption, editor, tip):
        self.form.addRow(caption, describe(editor, tip, name=caption))
        caption_label = self.form.labelForField(editor)
        if caption_label:
            caption_label.setToolTip(tip)

    def text(self, key, caption, value="", *, multiline=False, tip=None):
        editor = QPlainTextEdit(value) if multiline else QLineEdit(value)
        if multiline:
            editor.setFixedHeight(90)
        else:
            editor.setMaxLength(1000)
        self.field(caption, editor, tip or FIELD_HELP.get(key, f"Значение поля «{caption}»."))
        self.widgets[key] = editor

    def number(self, key, caption, value, low, high):
        editor = QDoubleSpinBox()
        editor.setDecimals(3)
        editor.setRange(low, high)
        editor.setValue(value)
        self.field(caption, editor, FIELD_HELP.get(key, f"Числовое значение поля «{caption}»."))
        self.widgets[key] = editor

    def toggle(self, key, caption, value):
        editor = QCheckBox(caption)
        editor.setChecked(value)
        self.form.addRow(describe(editor, FIELD_HELP.get(key, caption), name=caption))
        self.widgets[key] = editor

    def links(self, key, caption, rows, selected):
        if not rows:
            return
        editor = QListWidget()
        editor.setFixedHeight(78)
        for row in rows:
            item = QListWidgetItem(row["name"], editor)
            item.setData(Qt.ItemDataRole.UserRole, row["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if row["id"] in selected else Qt.CheckState.Unchecked)
        self.field(caption, editor, f"Отметьте карточки раздела «{caption}», которые используются в этом кадре.")
        self.widgets[key] = editor

    def values(self):
        result = {}
        for key, editor in self.widgets.items():
            if isinstance(editor, QPlainTextEdit):
                result[key] = editor.toPlainText().strip()
            elif isinstance(editor, QCheckBox):
                result[key] = editor.isChecked()
            elif isinstance(editor, QDoubleSpinBox):
                result[key] = editor.value()
            elif isinstance(editor, QListWidget):
                result[key] = [editor.item(i).data(Qt.ItemDataRole.UserRole) for i in range(editor.count())
                               if editor.item(i).checkState() == Qt.CheckState.Checked]
            else:
                result[key] = editor.text().strip()
        return result


def image_icon(path, edge=120):
    if not path:
        return QIcon()
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    if (size := reader.size()).isValid():
        reader.setScaledSize(size.scaled(edge, edge, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    return QIcon(QPixmap.fromImage(image)) if not image.isNull() else QIcon()


def image_service_fields(form, db, quality):
    providers = QComboBox()
    choices(providers, ((label, key) for key, label in IMAGE_PROVIDERS.items()), db.setting("studio_image_provider"))
    form.addRow("Генератор", describe(providers, "Выберите ChatGPT или Nano Banana.", name="Генератор"))
    resolution = QComboBox()
    choices(resolution, RESOLUTIONS, quality)
    form.addRow("Качество", describe(resolution, "Разрешение этого изображения может влиять на стоимость.", name="Качество"))
    return providers, resolution


def image_request(parent, db, title, prompt, quality):
    form = Inspector(parent, title, save_text="Добавить в очередь")
    providers, resolution = image_service_fields(form.form, db, quality)
    form.text("prompt", "Промт", prompt, multiline=True)
    form.widgets["prompt"].setFixedHeight(225)
    try:
        if form.exec() == QDialog.DialogCode.Accepted:
            return {"provider": providers.currentData(), "resolution": resolution.currentData(), **form.values()}
        return None
    finally:
        form.deleteLater()


class MediaPreview(QLabel):
    def __init__(self):
        super().__init__()
        self.source = QPixmap()
        self.setObjectName("studioPreview")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(140, 48)
        self.setAccessibleName("Предпросмотр материала")

    def show_file(self, file, message):
        self.source = QPixmap(str(file)) if file else QPixmap()
        self.setPixmap(QPixmap())
        self.setText(message if self.source.isNull() else "")
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.source.isNull():
            canvas = self.rect().adjusted(7, 7, -7, -7)
            image = self.source.scaled(canvas.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
            painter = QPainter(self)
            painter.drawPixmap(canvas.center() - image.rect().center(), image)
            painter.end()


class Timeline(QWidget):
    selected = Signal(str)
    track_names = ("Видео", *TRACKS)
    colors = ("#386ddb", "#178566", "#864bc4", "#b5632f", "#247b9b")

    def __init__(self, *, compact=False):
        super().__init__()
        self.spans = []
        self.row_height = 20 if compact else 29
        self.setMinimumHeight(24 + self.row_height * len(self.track_names))
        self.setAccessibleName("Таймлайн с дорожками видео, звука и субтитров")

    def viewport(self):
        duration = max(1, max((row["start"] + row["seconds"] for row in self.spans), default=0))
        return 84, max(1, self.width() - 96), duration

    def mousePressEvent(self, event):
        start, width, duration = self.viewport()
        point = event.position()
        row = int((point.y() - 23) // self.row_height)
        if point.x() >= start and 0 <= row < len(self.track_names):
            second = (point.x() - start) * duration / width
            item = next((span for span in reversed(self.spans) if span["track"] == self.track_names[row] and
                         span["start"] <= second < span["start"] + span["seconds"]), None)
            if item:
                self.selected.emit(item["id"])
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        foreground = self.palette().text().color()
        start, width, duration = self.viewport()
        painter.setPen(foreground)
        for i in range(5):
            x = start + i * width / 4
            painter.drawText(round(x if i < 4 else x - 40), 17, f"{i * duration / 4:.1f} с")
        for index, name in enumerate(self.track_names):
            top = 23 + index * self.row_height
            painter.setPen(foreground)
            painter.drawText(7, top + 14, name)
            for item in self.spans:
                if item["track"] != name:
                    continue
                x = start + item["start"] * width / duration
                length = max(2, item["seconds"] * width / duration)
                rectangle = QRectF(x + 1, top, max(2, length - 2), self.row_height - 3)
                painter.setBrush(QColor(self.colors[index]))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(rectangle, 4, 4)
                painter.save()
                painter.setClipRect(rectangle)
                painter.setPen(QColor("#ffffff"))
                painter.drawText(int(x + 5), top + 14, item["name"])
                painter.restore()
        painter.end()


def choose_file(parent, title, extensions):
    pattern = " ".join(f"*{suffix}" for suffix in sorted(extensions))
    path, _filter = QFileDialog.getOpenFileName(parent, title, "", f"Поддерживаемые файлы ({pattern})")
    return Path(path) if path else None


def choose_reference_files(parent):
    paths, _ = QFileDialog.getOpenFileNames(parent, "Выберите референсы", "",
                                           "Изображения (*.png *.jpg *.jpeg *.webp)")
    return [Path(path) for path in paths]


def open_media(folder, name):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(media_path(folder, name))))


def save_title_card(path, width, height, text):
    picture = QImage(width, height, QImage.Format.Format_RGB32)
    picture.fill(QColor("#080b13"))
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setPen(QColor("#f4f6fd"))
    font = QFont("Segoe UI")
    bounds = picture.rect().adjusted(width // 10, height // 10, -width // 10, -height // 10)
    flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWrapAnywhere)
    for size in range(min(width, height) // 14, 15, -3):
        font.setPixelSize(size)
        painter.setFont(font)
        if painter.boundingRect(bounds, flags, text).height() <= bounds.height():
            break
    painter.drawText(bounds, flags, text)
    painter.end()
    if not picture.save(str(path)):
        raise ValueError("Не удалось сохранить титры в папку проекта.")


def compare_images(parent, folder, variants):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Сравнение вариантов")
    dialog.resize(810, 480)
    row = QHBoxLayout(dialog)
    for path in variants:
        image = QLabel()
        image.setPixmap(QPixmap(str(media_path(folder, path))).scaled(
            365, 430, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(image, 1)
    dialog.exec()
