import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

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
        self.store.create("Другой фильм")
        project = self.store.create("Станция")
        self.db.settings({"studio_active": str(project)})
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
            self.assertEqual(dialog.project.currentData(), project)
            dialog.fields["name"].setText("Алиса")
            dialog.fields["look"].setPlainText("Карие глаза, короткие волосы.")
            dialog.lock.setChecked(True)
            self.assertEqual(dialog.add_references([front, profile, invalid]), 1)
            dialog.references.setCurrentRow(1)
            dialog.make_primary()
            with patch.object(Inspector, "exec", new=fill_prompt):
                dialog.prompts.edit(new=True)
            dialog.open_card.setChecked(True)
            dialog.accept()
            return dialog.result()

        action = next(action for action in self.chat.tools_menu.actions() if action.text() == "Создать персонажа…")
        with patch.object(CharacterTool, "exec", new=use_character_tool):
            action.trigger()

        self.assertIs(self.window.stack.currentWidget(), self.studio)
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

    def test_new_project_route_and_duplicate_validation(self):
        dialog = CharacterTool(self.chat, self.store, None, lambda _identifier: None)
        self.addCleanup(dialog.deleteLater)
        dialog.project_title.setText("Вертикальная история")
        dialog.project_format.setCurrentIndex(1)
        dialog.fields["name"].setText("Кира")
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        project, _card = dialog.result_card
        self.assertEqual(self.store.project(project)[1]["aspect"], "9:16")
        duplicate = CharacterTool(self.chat, self.store, project, lambda _identifier: None)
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
        dialog = CharacterTool(self.chat, self.store, project, lambda _identifier: None)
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
        with patch("creator_control.ui.studio.generate_image", side_effect=fake_generate), patch.object(
                self.window, "job", side_effect=immediate_job):
            self.studio.start_queue(confirmed=True)
        current = self.store.project(project)[1]["characters"][0]
        self.assertEqual(reference_files(current), [card["reference"], "generated.png"])
        self.assertEqual(self.store.jobs(project)[0]["state"], "done")
        self.store.undo(project)
        self.assertEqual(reference_files(self.store.project(project)[1]["characters"][0]), [card["reference"]])
