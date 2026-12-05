import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton

from creator_control.db import Database
from creator_control.studio import CARD_FIELDS, apply_stage, reference_files
from creator_control.studio_images import GEMINI_KEY
from creator_control.studio_media import project_folder
from creator_control.studio_store import StudioStore
from creator_control.ui.character_tool import CharacterTool
from creator_control.ui.main import Window
from creator_control.ui.studio_widgets import Inspector
from tests.test_core import MemoryVault


class CharacterToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Database(self.root / "creator.sqlite3")
        self.store = StudioStore(self.db)
        self.vault = MemoryVault()
        self.window = Window(self.db, self.vault)
        self.window.error = self.fail
        self.addCleanup(self.window.close)
        self.studio = self.window.page("studio")
        self.chat = self.window.page("chat")

    def picture(self, name, color):
        file = self.root / name
        image = QImage(96, 64, QImage.Format.Format_RGB32)
        image.fill(color)
        self.assertTrue(image.save(str(file)))
        return file

    def test_chat_plus_creates_card_with_reference_order_and_editable_prompts(self):
        previous = self.store.create("Другой фильм")
        project = self.store.create("Станция")
        self.db.settings({"studio_active": str(previous)})
        front = self.picture("front.png", 0xFF315271)
        profile = self.picture("profile.png", 0xFF693F4A)
        invalid = self.root / "invalid.png"
        invalid.write_text("invalid")
        self.window.navigate("chat")
        self.chat.editor.setPlainText("Мой черновик")

        def fill_prompt(form):
            form.widgets["title"].setText("Профиль")
            form.widgets["text"].setPlainText("Покажи левый профиль и синий плащ.")
            return QDialog.DialogCode.Accepted

        def use_character_tool(dialog):
            self.assertEqual(dialog.project.currentData(), previous)
            self.assertIn("«Другой фильм» → 3. Библиотека → Персонажи", dialog.destination.text())
            dialog.project.setCurrentIndex(dialog.project.findData(project))
            self.assertEqual(dialog.project.currentData(), project)
            self.assertIn("«Станция» → 3. Библиотека → Персонажи", dialog.destination.text())
            dialog.fields["name"].setText("Алиса")
            dialog.fields["look"].setPlainText("Карие глаза, короткие волосы.")
            dialog.lock.setChecked(True)
            self.assertEqual(dialog.add_references([front, profile, invalid]), 1)
            dialog.references.setCurrentRow(1)
            dialog.make_primary()
            with patch.object(Inspector, "exec", new=fill_prompt):
                dialog.prompts.edit(new=True)
            save = next(item for item in dialog.findChildren(QPushButton)
                        if item.text() == "Сохранить и открыть карточку")
            save.click()
            return dialog.result()

        action = next(action for action in self.chat.tools_menu.actions() if action.text() == "Создать персонажа…")
        with patch.object(CharacterTool, "exec", new=use_character_tool):
            action.trigger()

        self.assertIs(self.window.stack.currentWidget(), self.studio)
        self.assertEqual(self.studio.identifier, project)
        self.assertIs(self.studio.tabs.currentWidget(), self.studio.sections["library"])
        card = self.store.project(project)[1]["characters"][0]
        self.assertEqual(self.studio.library.selected_id(), card["id"])
        self.assertTrue(card["locked"])
        media = project_folder(self.db, project)
        self.assertEqual([(media / name).read_bytes() for name in reference_files(card)],
                         [profile.read_bytes(), front.read_bytes()])
        self.assertEqual(card["prompts"][0]["title"], "Профиль")
        library = self.studio.library
        library.prompts.set_rows(card["prompts"] + [{"title": "Анфас", "text": "Ровный свет."}], 1)
        self.assertEqual(len(self.store.project(project)[1]["characters"][0]["prompts"]), 2)
        library.send_prompt_to_chat()
        self.assertEqual(self.chat.editor.toPlainText(), "Мой черновик\n\nРовный свет.")
        self.chat.character_projects.aboutToShow.emit()
        menu = {action.text(): action for action in self.chat.character_projects.actions()}
        menu["Другой фильм"].trigger()
        self.assertEqual(self.studio.identifier, previous)
        self.assertIsNone(self.studio.library.selected_id())
        self.window.navigate("chat")
        self.chat.character_projects.aboutToShow.emit()
        next(action for action in self.chat.character_projects.actions() if action.text() == "Станция").trigger()
        self.assertEqual(self.studio.identifier, project)
        self.assertEqual(self.studio.library.selected_id(), card["id"])

    def test_batch_can_open_the_last_saved_card_after_switching_draft_projects(self):
        project = self.store.create("Станция")
        another = self.store.create("Другое кино")
        self.db.settings({"studio_active": str(project)})
        self.window.navigate("chat")

        def create_then_open(dialog):
            dialog.fields["name"].setText("Алиса")
            dialog.save(another=True)
            self.assertIn("«Алиса»", dialog.saved_note.text())
            self.assertIn("«Станция» → 3. Библиотека → Персонажи", dialog.saved_note.text())
            dialog.project.setCurrentIndex(dialog.project.findData(another))
            dialog.fields["name"].setText("Новый черновик")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as confirm:
                dialog.open_saved.click()
            confirm.assert_called_once()
            self.assertFalse(dialog.result())
            self.assertEqual(dialog.fields["name"].text(), "Новый черновик")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                dialog.open_saved.click()
            return dialog.result()

        with patch.object(CharacterTool, "exec", new=create_then_open):
            self.chat.character_action.trigger()
        card = self.store.project(project)[1]["characters"][0]
        self.assertEqual(self.studio.identifier, project)
        self.assertEqual(self.studio.library.selected_id(), card["id"])
        self.assertEqual(self.store.project(another)[1]["characters"], [])

    def test_new_project_route_and_duplicate_validation(self):
        dialog = CharacterTool(self.chat, self.store, None, lambda _identifier: None, service=self.studio.service)
        self.addCleanup(dialog.deleteLater)
        dialog.project_title.setText("Вертикальная история")
        dialog.project_format.setCurrentIndex(1)
        dialog.fields["name"].setText("Кира")
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        project, _card = dialog.result_card
        self.assertEqual(self.store.project(project)[1]["aspect"], "9:16")
        duplicate = CharacterTool(self.chat, self.store, project, lambda _identifier: None, service=self.studio.service)
        self.addCleanup(duplicate.deleteLater)
        duplicate.fields["name"].setText("КИРА")
        duplicate.accept()
        self.assertIsNone(duplicate.result_card)
        self.assertIn("уже есть персонаж", duplicate.status.text())
        self.assertEqual(len(self.store.project(project)[1]["characters"]), 1)
        self.store.undo(project)
        self.assertEqual(self.store.project(project)[1]["characters"], [])

    def test_library_can_create_many_characters_and_reset_the_form_between_cards(self):
        project = self.store.create("Поезд")
        self.window.navigate("studio")
        self.studio.go_to_tab("library")
        self.studio.library.select_group("characters")
        original = self.picture("portrait.png", 0xFF315271)

        def verify_template(form):
            self.assertEqual(form.widgets["title"].text(), "Портрет анфас")
            self.assertIn("Камера на уровне глаз", form.widgets["text"].toPlainText())
            return QDialog.DialogCode.Accepted

        def create_cards(dialog):
            self.assertFalse(dialog.project.isEnabled())
            self.assertEqual(dialog.project.currentData(), project)
            dialog.fields["name"].setText("Мира")
            dialog.fill_example()
            self.assertEqual(dialog.fields["name"].text(), "Мира")
            self.assertTrue(dialog.fields["look"].toPlainText())
            dialog.add_references([original])
            dialog.lock.setChecked(True)
            template = next(item for item in dialog.prompts.findChildren(QPushButton)
                            if item.text() == "Шаблон портрета")
            with patch.object(Inspector, "exec", new=verify_template):
                template.click()
            again = next(item for item in dialog.findChildren(QPushButton) if item.text() == "Сохранить и добавить ещё")
            again.click()
            self.assertEqual(dialog.fields["name"].text(), "")
            self.assertEqual(dialog.sources, [])
            self.assertEqual(dialog.prompts.rows, [])
            self.assertFalse(dialog.lock.isChecked())
            for index in range(1, 13):
                dialog.fields["name"].setText(f"Персонаж {index}")
                again.click()
            self.assertEqual(dialog.project.currentData(), project)
            self.assertIn("· 13", dialog.character_count.text())
            dialog.reject()
            return dialog.result()

        with patch.object(CharacterTool, "exec", new=create_cards):
            self.studio.library.edit_card(new=True)

        characters = self.store.project(project)[1]["characters"]
        self.assertEqual(len(characters), 13)
        self.assertEqual(len({card["id"] for card in characters}), 13)
        self.assertEqual(characters[0]["prompts"][0]["title"], "Портрет анфас")
        self.assertTrue(reference_files(characters[0]))
        self.assertEqual(reference_files(characters[1]), [])
        self.assertEqual(self.studio.library.selected_id(), characters[-1]["id"])

    def test_ai_stage_preserves_the_full_cast(self):
        project = self.store.create("Поезд")
        state = self.store.project(project)[1]
        cards = {group: [] for group in CARD_FIELDS}
        cards["characters"] = [{"name": f"Персонаж {index}"} for index in range(20)]
        result = apply_stage(state, "art", cards)
        self.assertEqual(len(result["characters"]), 20)
        self.assertEqual(apply_stage(result, "art", cards)["characters"], result["characters"])

    def test_generated_reference_returns_to_character_and_keeps_primary(self):
        project = self.store.create("Станция", {"визуальный стиль": "Синий час"})
        self.db.settings({"studio_active": str(project)})
        dialog = CharacterTool(self.chat, self.store, project, lambda _identifier: None, service=self.studio.service)
        self.addCleanup(dialog.deleteLater)
        dialog.fields["name"].setText("Алиса")
        dialog.fields["look"].setPlainText("Веснушки.")
        dialog.lock.setChecked(True)
        dialog.add_references([self.picture("front.png", 0xFF315271)])
        _, card = dialog.save_character()
        self.window.navigate("studio")
        self.studio.go_to_tab("library")
        self.studio.library.select_character(card["id"])
        self.vault[GEMINI_KEY] = "test-key"
        self.db.settings({"studio_image_provider": "gemini"})

        def fake_generate(_service, folder, state, **options):
            self.assertEqual(state["aspect"], "1:1")
            self.assertEqual(options["provider"], "gemini")
            self.assertIn("Веснушки.", options["custom_prompt"])
            self.assertIn("Синий час", options["custom_prompt"])
            self.assertIn("Портрет в профиль", options["custom_prompt"])
            self.assertEqual(options["reference_names"], [card["reference"]])
            shutil.copyfile(folder / card["reference"], folder / "generated.png")
            return "generated.png"

        def immediate_job(_activity, fn, completed, **_kwargs):
            completed(fn())

        with patch.object(Inspector, "exec", return_value=QDialog.DialogCode.Accepted):
            self.studio.library.generate_reference("Портрет в профиль")
        with patch("creator_control.studio_media.generate_image", side_effect=fake_generate), patch.object(
                self.window, "job", side_effect=immediate_job):
            self.studio.start_queue(confirmed=True)
        current = self.store.project(project)[1]["characters"][0]
        self.assertEqual(reference_files(current), [card["reference"], "generated.png"])
        self.assertEqual(self.store.jobs(project)[0]["state"], "done")
        self.store.undo(project)
        self.assertEqual(reference_files(self.store.project(project)[1]["characters"][0]), [card["reference"]])

    def test_create_form_generates_an_image_and_shows_it_in_the_confirmed_card(self):
        project = self.store.create("Поезд", {"визуальный стиль": "Синий час"})
        revision, state = self.store.project(project)
        del state["resolution"]
        self.store.save(project, revision, state, "Проект из предыдущей версии")
        dialog = CharacterTool(self.chat, self.store, project, lambda _identifier: None, service=self.studio.service)
        self.addCleanup(dialog.deleteLater)
        dialog.fields["name"].setText("Алиса")
        dialog.fields["look"].setPlainText("Веснушки.")
        dialog.lock.setChecked(True)
        dialog.add_references([self.picture("front.png", 0xFF315271)])
        self.db.settings({"studio_image_provider": "gemini"})

        def verify_prompt(form):
            prompt = form.widgets["prompt"].toPlainText()
            self.assertIn("Веснушки.", prompt)
            self.assertIn("Синий час", prompt)
            self.assertTrue(form.widgets["use_primary"].isChecked())
            form.widgets["prompt"].setPlainText(prompt + "\nТри четверти.")
            return QDialog.DialogCode.Accepted

        def fake_generate(_service, folder, state, **options):
            self.assertEqual(state["aspect"], "1:1")
            self.assertEqual(options["provider"], "gemini")
            self.assertEqual(options["resolution"], "HD")
            self.assertIn("Три четверти.", options["custom_prompt"])
            reference = options["reference_names"][0]
            shutil.copyfile(folder / reference, folder / "generated.png")
            return "generated.png"

        with patch.object(Inspector, "exec", new=verify_prompt):
            dialog.generate_button.click()
            self.assertIn("API-ключ", dialog.status.text())
            self.assertEqual(self.store.project(project)[1]["characters"], [])
            self.assertEqual(self.store.jobs(project), [])
            self.vault[GEMINI_KEY] = "test-key"
            with patch("creator_control.studio_media.generate_image", side_effect=fake_generate):
                dialog.generate_button.click()
                for _ in range(150):
                    if dialog.worker is None:
                        break
                    QTest.qWait(20)
                self.assertIsNone(dialog.worker)
                self.assertTrue(QThreadPool.globalInstance().waitForDone(2000))

        self.assertIn("Изображение сохранено", dialog.status.text())
        self.assertIn("«Алиса»", dialog.preview_caption.text())
        self.assertFalse(dialog.reference_preview.source.isNull())
        self.assertEqual(dialog.fields["name"].text(), "")
        self.assertEqual(dialog.sources, [])
        card = self.store.project(project)[1]["characters"][0]
        self.assertEqual(reference_files(card)[-1], "generated.png")
        self.assertEqual(self.store.jobs(project)[0]["state"], "done")
        dialog.open_saved.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
