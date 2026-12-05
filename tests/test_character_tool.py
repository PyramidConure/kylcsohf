import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox, QPushButton, QWidget

from creator_control.db import Database
from creator_control.studio import CARD_FIELDS, apply_stage, reference_files
from creator_control.chat import KEY_NAME
from creator_control.studio_images import GEMINI_KEY
from creator_control.studio_media import complete_character_reference, project_folder
from creator_control.studio_store import StudioStore
from creator_control.ui.character_image import CharacterImage, REFERENCE_ID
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

    def test_chat_character_shortcuts_open_the_image_tool(self):
        project = self.store.create("Поезд")
        self.window.navigate("chat")
        opened = []

        def verify_dialog(form):
            self.assertEqual(form.project.currentData(), project)
            form.tabs.setCurrentIndex(3)
            self.assertEqual(form.tabs.tabText(3), "4. Изображение")
            for mode in ("passport", "reference", "prompt"):
                form.image_form.source_buttons[mode].click()
                verify_source(form.image_form, mode)
            opened.append(form.project.currentData())
            return QDialog.DialogCode.Rejected

        def verify_source(image, mode):
            self.assertEqual(image.mode, mode)
            self.assertFalse(image.save_button.isEnabled())
            self.assertEqual(image.character_name.text(), "")
            return QDialog.DialogCode.Rejected

        welcome = self.chat.canvas.findChild(QWidget, "chatWelcome")
        shortcut = next(item for item in welcome.findChildren(QPushButton) if item.text() == "Создать персонажа")
        with patch.object(CharacterTool, "exec", new=verify_dialog):
            self.chat.character_button.click()
            shortcut.click()
        self.assertEqual(opened, [project, project])

    def test_image_dialog_explains_missing_key_and_connects_without_submitting(self):
        project = self.store.create("Поезд")
        _, state = self.store.project(project)
        form = CharacterImage(self.chat, self.db, state, {"name": ""}, [], source="prompt", immediate="new",
                              vault=self.vault)
        self.addCleanup(form.deleteLater)
        submitted = []
        form.submitted.connect(submitted.append)
        form.character_name.setText("Кира")
        form.editor.setPlainText("Портрет в мягком свете.")
        self.assertIn("добавьте API-ключ", form.connection.text())
        self.assertEqual(form.key_input.echoMode(), QLineEdit.EchoMode.Password)
        form.submit()
        self.assertFalse(submitted)
        form.key_input.setText("invalid")
        form.save_key.click()
        self.assertIn("Проверьте ключ", form.connection.text())
        self.assertIsNone(self.vault.get(KEY_NAME))
        form.key_input.setText("local-test-credential-only")
        form.save_key.click()
        self.assertTrue(self.vault.get(KEY_NAME))
        self.assertEqual(form.key_input.text(), "")
        self.assertIn("ключ сохранён", form.connection.text())
        self.assertFalse(submitted)
        self.assertTrue(form.save_button.isEnabled())
        form.providers.setCurrentIndex(form.providers.findData("gemini"))
        self.assertFalse(form.save_button.isEnabled())
        self.assertEqual(form.editor.toPlainText(), "Портрет в мягком свете.")
        self.assertEqual(self.store.jobs(project), [])
        self.assertEqual(self.store.project(project)[1]["characters"], [])

    def test_image_sources_refresh_from_passport_and_selected_prompt_without_losing_manual_edits(self):
        project = self.store.create("Поезд", {"визуальный стиль": "Синий час"})
        dialog = CharacterTool(self.chat, self.store, project, lambda _identifier: None, service=self.studio.service)
        self.addCleanup(dialog.deleteLater)
        dialog.fields["name"].setText("Кира")
        dialog.fields["look"].setPlainText("Тёмное каре.")
        dialog.fields["wardrobe"].setText("Синий плащ.")
        prompts = [{"title": "Анфас", "text": "Стоит у окна."}, {"title": "Профиль", "text": "Читает письмо."}]
        dialog.prompts.load(prompts)
        dialog.tabs.setCurrentIndex(3)
        image = dialog.image_form
        self.assertIn("Тёмное каре.", image.request()["prompt"])
        self.assertIn("Синий час", image.request()["prompt"])
        self.assertIn("Стоит у окна.", image.request()["prompt"])
        image.add_prompt.setChecked(False)
        self.assertNotIn("Стоит у окна.", image.request()["prompt"])
        image.add_prompt.setChecked(True)
        original_provider = image.providers.currentData()
        image.providers.setCurrentIndex(1 - image.providers.currentIndex())

        dialog.tabs.setCurrentIndex(2)
        dialog.prompts.list.setCurrentRow(1)
        dialog.prompts.use_in_image.click()
        self.assertEqual(dialog.tabs.currentIndex(), 3)
        self.assertIs(dialog.image_form, image)
        self.assertEqual(image.mode, "prompt")
        self.assertNotEqual(image.providers.currentData(), original_provider)
        self.assertIn("Читает письмо.", image.request()["prompt"])
        self.assertIn("Синий плащ.", image.request()["prompt"])
        image.add_passport.setChecked(False)
        self.assertEqual(image.request()["prompt"], "Читает письмо.")
        image.add_passport.setChecked(True)

        image.editor.setPlainText("Моя ручная правка.")
        dialog.tabs.setCurrentIndex(0)
        dialog.fields["wardrobe"].setText("Зелёный плащ.")
        dialog.tabs.setCurrentIndex(3)
        self.assertEqual(image.mode, "passport")
        self.assertIn("Зелёный плащ.", image.request()["prompt"])
        image.source_buttons["prompt"].click()
        self.assertEqual(image.request()["prompt"], "Моя ручная правка.")
        image.rebuild.click()
        self.assertIn("Зелёный плащ.", image.request()["prompt"])
        self.assertIn("Читает письмо.", image.request()["prompt"])
        image.saved.setCurrentIndex(0)
        image.custom_task.setPlainText("Входит в вагон.")
        self.assertIn("Входит в вагон.", image.request()["prompt"])
        self.assertIn("Тёмное каре.", image.request()["prompt"])
        self.assertEqual(image.request()["reference_files"], [])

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
        dialog.add_references([self.picture("front.png", 0xFF315271), self.picture("side.png", 0xFF693F4A)])
        _, card = dialog.save_character()
        self.window.navigate("studio")
        self.studio.go_to_tab("library")
        library = self.studio.library
        library.select_character(card["id"])
        library.refs.setCurrentRow(1)
        self.vault[GEMINI_KEY] = "test-key"
        self.db.settings({"studio_image_provider": "gemini"})

        def fake_generate(_service, folder, state, **options):
            self.assertEqual(state["aspect"], "1:1")
            self.assertEqual(options["provider"], "gemini")
            self.assertIn("Сделай плащ красным", options["custom_prompt"])
            self.assertNotIn("Синий час", options["custom_prompt"])
            self.assertEqual(options["reference_names"], [card["references"][1], card["references"][0]])
            shutil.copyfile(folder / card["references"][1], folder / "generated.png")
            return "generated.png"

        def immediate_job(_activity, fn, completed, **_kwargs):
            completed(fn())

        def verify_edit(parent, db, state, card, references, **options):
            form = CharacterImage(parent, db, state, card, references, **options)
            self.assertEqual(form.mode, "reference")
            self.assertEqual(form.reference.currentItem().data(REFERENCE_ID), card["references"][1])
            self.assertIn("Объедини выбранные референсы", form.request()["prompt"])
            form.editor.setPlainText("Сделай плащ красным")
            result = form.request()
            form.deleteLater()
            return result

        with patch("creator_control.ui.studio_library.character_image_request", new=verify_edit):
            library.edit_ref.click()
        payload = json.loads(self.store.jobs(project)[0]["payload"])
        self.assertEqual(payload["reference_files"], [card["references"][1], card["references"][0]])
        with patch("creator_control.studio_media.generate_image", side_effect=fake_generate), patch.object(
                self.window, "job", side_effect=immediate_job):
            self.studio.start_queue(confirmed=True)
        current = self.store.project(project)[1]["characters"][0]
        self.assertEqual(reference_files(current), [*card["references"], "generated.png"])
        self.assertEqual(self.store.jobs(project)[0]["state"], "done")
        self.store.undo(project)
        self.assertEqual(reference_files(self.store.project(project)[1]["characters"][0]), card["references"])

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
        dialog.prompts.load([{"title": "Профиль", "text": "Резкий свет и профиль."}])
        self.db.settings({"studio_image_provider": "gemini"})

        def verify_prompt(form):
            self.assertEqual(form.mode, "passport")
            self.assertIn("Веснушки.", form.editor.toPlainText())
            self.assertIn("Синий час", form.editor.toPlainText())
            self.assertIn("Резкий свет", form.editor.toPlainText())
            self.assertEqual(form.request()["reference_files"], [])
            form.source_buttons["prompt"].click()
            self.assertIn("Резкий свет и профиль.", form.editor.toPlainText())
            self.assertIn("Веснушки.", form.editor.toPlainText())
            form.editor.setPlainText("Мой портрет в три четверти.")
            form.source_buttons["reference"].click()
            self.assertIsNone(form.request())
            form.editor.setPlainText("Поменяй цвет плаща")
            self.assertEqual(form.request()["reference_files"], [0])
            form.source_buttons["prompt"].click()
            self.assertEqual(form.editor.toPlainText(), "Мой портрет в три четверти.")
            return QDialog.DialogCode.Accepted

        def fake_generate(_service, folder, state, **options):
            self.assertEqual(state["aspect"], "1:1")
            self.assertEqual(options["provider"], "gemini")
            self.assertEqual(options["resolution"], "HD")
            self.assertIn("Резкий свет и профиль.", options["custom_prompt"])
            self.assertIn("Веснушки.", options["custom_prompt"])
            self.assertNotIn("Мой портрет в три четверти.", options["custom_prompt"])
            self.assertFalse(options["reference_names"])
            shutil.copyfile(self.root / "front.png", folder / "generated.png")
            return "generated.png"

        dialog.tabs.setCurrentIndex(3)
        form = dialog.image_form
        verify_prompt(form)
        form.rebuild.click()
        form.submit()
        self.assertIn("API-ключ", form.connection.text())
        self.assertEqual(self.store.project(project)[1]["characters"], [])
        self.assertEqual(self.store.jobs(project), [])
        self.vault[GEMINI_KEY] = "test-key"
        form.refresh_connection()
        with patch("creator_control.studio_media.generate_image", side_effect=fake_generate):
            form.save_button.click()
            for _ in range(150):
                if dialog.worker is None:
                    break
                QTest.qWait(20)
            self.assertIsNone(dialog.worker)
            self.assertTrue(QThreadPool.globalInstance().waitForDone(2000))

        self.assertIn("Изображение сохранено", dialog.status.text())
        self.assertEqual(dialog.tabs.currentIndex(), 3)
        self.assertFalse(dialog.image_form.output.source.isNull())
        self.assertIn("«Алиса»", dialog.preview_caption.text())
        self.assertFalse(dialog.reference_preview.source.isNull())
        self.assertEqual(dialog.fields["name"].text(), "")
        self.assertEqual(dialog.sources, [])
        card = self.store.project(project)[1]["characters"][0]
        self.assertEqual(reference_files(card)[-1], "generated.png")
        self.assertEqual(self.store.jobs(project)[0]["state"], "done")

        def verify_variant(form):
            self.assertEqual(form.mode, "reference")
            self.assertEqual(form.reference.currentItem().data(REFERENCE_ID), "generated.png")
            form.editor.setPlainText("Замени фон на серый")
            return QDialog.DialogCode.Accepted

        def fake_edit(_service, folder, _state, **options):
            self.assertEqual(options["reference_names"], ["generated.png", card["reference"]])
            self.assertIn("Замени фон на серый", options["custom_prompt"])
            shutil.copyfile(folder / "generated.png", folder / "edited.png")
            return "edited.png"

        verify_variant(dialog.image_form)
        with patch("creator_control.studio_media.generate_image", side_effect=fake_edit):
            dialog.image_form.save_button.click()
            for _ in range(150):
                if dialog.worker is None:
                    break
                QTest.qWait(20)
            self.assertIsNone(dialog.worker)
            self.assertTrue(QThreadPool.globalInstance().waitForDone(2000))
        characters = self.store.project(project)[1]["characters"]
        self.assertEqual(len(characters), 1)
        self.assertEqual(reference_files(characters[0]), [*reference_files(card), "edited.png"])
        self.assertEqual(dialog.generated_file.name, "edited.png")
        dialog.open_saved.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_reference_retry_rejects_a_removed_source_and_legacy_job_keeps_working(self):
        project = self.store.create("Поезд")
        dialog = CharacterTool(self.chat, self.store, project, lambda _identifier: None, service=self.studio.service)
        self.addCleanup(dialog.deleteLater)
        dialog.fields["name"].setText("Алиса")
        dialog.add_references([self.picture("front.png", 0xFF315271)])
        _, card = dialog.save_character()
        old_options = {"character": card["id"], "provider": "gemini", "resolution": "HD",
                       "prompt": "Портрет", "use_primary": True}
        job_id, = self.store.enqueue(project, [("character_reference", old_options | {
            "source": "reference", "reference_files": [card["reference"], "detached.png"]})])
        with patch("creator_control.studio_media.generate_image") as request:
            with self.assertRaisesRegex(ValueError, "больше не привязан"):
                complete_character_reference(self.store, self.studio.service, self.store.claim(project, [job_id]))
            request.assert_not_called()
        self.assertEqual(self.store.jobs(project)[0]["state"], "failed")

        legacy_id, = self.store.enqueue(project, [("character_reference", old_options)])
        with patch("creator_control.studio_media.generate_image", return_value="variant.png") as request:
            complete_character_reference(self.store, self.studio.service, self.store.claim(project, [legacy_id]))
            self.assertEqual(request.call_args.kwargs["reference_names"], [card["reference"]])
        self.assertEqual(self.store.jobs(project)[0]["state"], "done")

    def test_batch_appears_in_image_picker_and_limit_does_not_remove_files(self):
        project = self.store.create("Поезд")
        dialog = CharacterTool(self.chat, self.store, project, lambda _identifier: None, service=self.studio.service)
        self.addCleanup(dialog.deleteLater)
        dialog.fields["name"].setText("Кира")
        images = [self.picture(f"portrait-{i}.png", 0xFF315271 + i) for i in range(17)]
        dialog.tabs.setCurrentIndex(1)
        dialog.tabs.setCurrentIndex(3)
        with patch("creator_control.ui.character_tool.choose_reference_files", return_value=images):
            dialog.choose_references()
        self.assertEqual(dialog.references.count(), len(images))
        form = dialog.image_form
        self.assertEqual(form.reference.count(), len(images))
        self.assertEqual(form.selected_references(), list(range(len(images))))
        form.editor.setPlainText("Сохрани лицо и сделай фон тёмным.")
        self.assertIsNone(form.request())
        self.assertIn("до 16", form.requirement.text())
        form.reference.item(16).setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual(form.request()["reference_files"], list(range(16)))
        form.reference.setCurrentRow(3)
        form.role.setCurrentIndex(form.role.findData("base"))
        self.assertEqual(form.request()["reference_files"][:2], [3, 0])
        self.assertFalse(form.preview.source.isNull())
        form.set_attachments(current_only=True)
        self.assertEqual(form.request()["reference_files"], [3])
        form.reference.item(1).setCheckState(Qt.CheckState.Checked)
        form.reference.item(7).setCheckState(Qt.CheckState.Checked)
        form.reference.setCurrentRow(1)
        form.role.setCurrentIndex(form.role.findData("appearance"))
        form.reference.setCurrentRow(7)
        form.role.setCurrentIndex(form.role.findData("wardrobe"))
        self.assertFalse(form.editor.isReadOnly())
        form.editor.selectAll()
        QTest.keyClicks(form.editor, "Mix these sources")
        self.assertEqual(form.editor.toPlainText(), "Mix these sources")
        self.assertIn("Изображение 2 — черты лица", form.request()["prompt"])
        self.assertIn("Изображение 3 — одежда", form.request()["prompt"])

        def fake_generate(_service, folder, _state, **_options):
            shutil.copyfile(images[0], folder / "result.png")
            return "result.png"

        with patch("creator_control.studio_media.generate_image", side_effect=fake_generate) as generate:
            self.vault[KEY_NAME] = "test-key"
            form.refresh_connection()
            form.save_button.click()
            for _ in range(150):
                if dialog.worker is None:
                    break
                QTest.qWait(20)
            self.assertIsNone(dialog.worker)
            self.assertTrue(QThreadPool.globalInstance().waitForDone(2000))
            card = self.store.project(project)[1]["characters"][0]
            expected = [card["references"][index] for index in (3, 1, 7)]
            self.assertEqual(generate.call_args.kwargs["reference_names"], expected)
            self.assertIn("Mix these sources", generate.call_args.kwargs["custom_prompt"])
            self.assertIn("Изображение 3 — одежда", generate.call_args.kwargs["custom_prompt"])
            self.assertEqual(len(reference_files(card)), len(images) + 1)
            self.assertEqual(dialog.image_form.reference.count(), len(images) + 1)
            self.assertFalse(dialog.image_form.output.source.isNull())
