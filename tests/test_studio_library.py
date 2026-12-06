import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

from creator_control.chat import KEY_NAME
from creator_control.db import Database
from creator_control.studio import CARD_FIELDS, create_shot, reference_files, shot_prompt
from creator_control.studio_media import project_folder
from creator_control.studio_store import StudioStore
from creator_control.ui.character_image import CharacterImage
from creator_control.ui.main import Window
from creator_control.ui.studio_widgets import Inspector
from tests.test_core import MemoryVault


class StudioLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temp.cleanup)
        self.db = Database(Path(temp.name) / "library.sqlite3")
        self.store = StudioStore(self.db)
        self.project = self.store.create("Экспедиция")
        revision, state = self.store.project(self.project)
        self.folder = project_folder(self.db, self.project)
        self.save_picture("old.png", 0xFF315271)
        self.save_picture("side.png", 0xFF693F4A)
        self.legacy = dict.fromkeys(CARD_FIELDS["characters"], "") | {
            "id": "person-1", "name": "Алиса", "description": "Астроном", "locked": True, "reference": "old.png"
        }
        self.multi = self.legacy | {
            "id": "person-2", "name": "Борис", "description": "Механик", "locked": False,
            "reference": "side.png", "references": ["old.png", "side.png"]
        }
        self.location = dict.fromkeys(CARD_FIELDS["locations"], "") | {
            "id": "station", "name": "Станция", "locked": False, "reference": ""
        }
        self.shot = create_shot("Радиосигнал") | {"characters": [self.legacy["id"]], "locations": [self.location["id"]]}
        state = state | {"characters": [self.legacy, self.multi],
                         "locations": [self.location], "shots": [self.shot]}
        self.store.save(self.project, revision, state, "Материалы для проверки библиотеки")
        self.db.settings({"studio_active": str(self.project)})

    def save_picture(self, name, color):
        image = QImage(96, 64, QImage.Format.Format_RGB32)
        image.fill(color)
        self.assertTrue(image.save(str(self.folder / name)))

    def open_library(self):
        window = Window(self.db, MemoryVault())
        self.addCleanup(window.close)
        window.error = self.fail
        window.confirm = lambda *_: True
        window.navigate("studio")
        studio = window.page("studio")
        studio.go_to_tab("library")
        studio.library.select_group("characters")
        return studio

    @staticmethod
    def ids(widget):
        return [widget.item(i).data(Qt.ItemDataRole.UserRole) for i in range(widget.count())]

    def test_existing_reference_and_reverse_links_remain_visible_when_filtering(self):
        studio = self.open_library()
        library = studio.library
        self.assertEqual(list(reference_files(self.legacy)), ["old.png"])
        self.assertEqual(list(reference_files(self.multi)), ["side.png", "old.png"])
        self.assertCountEqual(self.ids(library.cards), [self.legacy["id"], self.multi["id"]])
        library.search.setText("астроном")
        self.assertEqual(self.ids(library.cards), [self.legacy["id"]])
        self.assertEqual(library.selected_id(), self.legacy["id"])
        self.assertEqual(self.ids(library.refs), ["old.png"])
        self.assertEqual(library.linked.rowCount(), 1)
        self.assertEqual(library.linked.item(0, 0).data(Qt.ItemDataRole.UserRole), self.shot["id"])

        library.search.setText("запрос без совпадений")
        self.assertEqual(library.cards.count(), 0)
        self.assertIsNone(library.selected_id())
        library.search.clear()
        library.select_group("locations")
        self.assertEqual(self.ids(library.cards), [self.location["id"]])
        self.assertEqual(self.ids(library.refs), [])

    def test_primary_reference_and_removal_can_be_undone(self):
        studio = self.open_library()
        library = studio.library
        library.search.setText("Борис")
        self.assertEqual(library.selected_id(), self.multi["id"])
        library.detail_tabs.setCurrentIndex(1)
        self.assertIn("old.png", self.ids(library.refs))
        library.refs.setCurrentRow(self.ids(library.refs).index("old.png"))
        library.set_primary()
        state = self.store.project(self.project)[1]
        self.assertEqual(state["characters"][1]["reference"], "old.png")
        library.refs.setCurrentRow(self.ids(library.refs).index("old.png"))
        library.remove_reference()
        state = self.store.project(self.project)[1]
        self.assertEqual(list(reference_files(state["characters"][1])), ["side.png"])
        self.assertTrue((self.folder / "old.png").is_file())
        studio.undo(False)
        state = self.store.project(self.project)[1]
        self.assertEqual(list(reference_files(state["characters"][1])), ["old.png", "side.png"])
        self.assertCountEqual(self.ids(library.refs), ["old.png", "side.png"])
        studio.undo(False)
        state = self.store.project(self.project)[1]
        self.assertEqual(state["characters"][1]["reference"], "side.png")

    def test_renaming_card_keeps_shot_binding(self):
        studio = self.open_library()
        library = studio.library
        library.search.setText("Алиса")

        def rename(form):
            form.widgets["name"].setText("Алиса Орлова")
            return QDialog.DialogCode.Accepted

        with patch.object(Inspector, "exec", new=rename):
            library.edit_card()
        state = self.store.project(self.project)[1]
        self.assertEqual(state["characters"][0]["id"], self.legacy["id"])
        self.assertEqual(state["shots"][0]["characters"], [self.legacy["id"]])
        prompt, _ = shot_prompt(state, state["shots"][0], "OpenAI GPT Image")
        self.assertIn("Алиса Орлова", prompt)
        self.assertEqual(library.selected_id(), self.legacy["id"])
        self.assertEqual(library.linked.rowCount(), 1)

    def test_attach_card_from_library_updates_shot_without_overwriting_other_links(self):
        studio = self.open_library()
        library = studio.library
        library.search.setText("Борис")
        library.detail_tabs.setCurrentIndex(2)
        self.assertEqual(library.linked.rowCount(), 0)

        def attach(form):
            form.widgets["shots"].item(0).setCheckState(Qt.CheckState.Checked)
            return QDialog.DialogCode.Accepted

        with patch.object(Inspector, "exec", new=attach):
            library.attach_to_shots()
        shot = self.store.project(self.project)[1]["shots"][0]
        self.assertEqual(shot["characters"], [self.legacy["id"], self.multi["id"]])
        self.assertEqual(shot["locations"], [self.location["id"]])
        self.assertEqual(library.linked.rowCount(), 1)
        self.assertEqual(library.linked.item(0, 0).data(Qt.ItemDataRole.UserRole), self.shot["id"])

    def test_import_reference_batch_preserves_primary_and_can_be_undone(self):
        studio = self.open_library()
        library = studio.library
        sources = []
        for index in range(10):
            title = f"portrait-{index}.png"
            self.save_picture(title, 0xFF315271 + index)
            sources.append(self.folder / title)
        invalid = self.folder / "invalid.png"
        invalid.write_text("invalid", encoding="utf-8")
        library.select_character(self.legacy["id"])
        with patch("creator_control.ui.studio_library.choose_reference_files",
                   return_value=[*sources, invalid, sources[0]]):
            library.add_ref.click()

        card = self.store.project(self.project)[1]["characters"][0]
        self.assertEqual(reference_files(card)[0], "old.png")
        added = reference_files(card)[1:]
        self.assertEqual(len(added), len(sources))
        self.assertEqual([card["reference_labels"][name] for name in added], [path.name for path in sources])
        self.assertEqual([(self.folder / name).read_bytes() for name in added], [path.read_bytes() for path in sources])
        self.assertEqual(library.refs.count(), 11)
        self.store.undo(self.project)
        self.assertEqual(reference_files(self.store.project(self.project)[1]["characters"][0]), ["old.png"])

    def test_location_generation_combines_description_prompts_and_references(self):
        studio = self.open_library()
        library = studio.library
        studio.vault[KEY_NAME] = "test-key"
        library.select_group("locations")
        self.assertTrue(library.detail_tabs.isTabVisible(3))

        def describe_location(form):
            form.widgets["description"].setPlainText("Вокзал из тёмного кирпича и одна островная платформа.")
            form.widgets["look"].setPlainText("Мягкий свет с востока.")
            return QDialog.DialogCode.Accepted

        with patch.object(Inspector, "exec", new=describe_location):
            library.edit_card()
        library.prompts.set_rows([{"title": "Утро", "text": "Перрон в утреннем тумане."}], 0)
        paths = [self.folder / "old.png", self.folder / "side.png"]
        with patch("creator_control.ui.studio_library.choose_reference_files", return_value=paths):
            library.add_ref.click()
        state = self.store.project(self.project)[1]
        original_refs = reference_files(state["locations"][0])

        def image_options(parent, db, state, card, references, **options):
            self.assertEqual(options["group"], "locations")
            panel = CharacterImage(parent, db, state, card, references, **options)
            self.assertEqual(panel.source_buttons["passport"].text(), "По описанию")
            description = panel.request()["prompt"]
            self.assertIn("География и ориентиры", description)
            self.assertIn("Мягкий свет с востока.", description)
            self.assertIn("Перрон в утреннем тумане.", description)
            panel.source_buttons["prompt"].click()
            panel.add_passport.setChecked(False)
            self.assertEqual(panel.request()["prompt"], "Перрон в утреннем тумане.")
            panel.add_passport.setChecked(True)
            panel.source_buttons["reference"].click()
            panel.reference.setCurrentRow(1)
            panel.role.setCurrentIndex(panel.role.findData("architecture"))
            request = panel.request()
            panel.deleteLater()
            return request

        def generate(_service, folder, state, **options):
            self.assertEqual(state["aspect"], "9:16")
            self.assertEqual(options["reference_names"], original_refs)
            self.assertIn("Станция", options["custom_prompt"])
            self.assertIn("География и ориентиры", options["custom_prompt"])
            self.assertIn("Перрон в утреннем тумане.", options["custom_prompt"])
            self.assertIn("архитектурные элементы", options["custom_prompt"])
            shutil.copyfile(folder / original_refs[0], folder / "station.png")
            return "station.png"

        def run_now(_activity, fn, completed, **_options):
            completed(fn())

        with patch("creator_control.ui.studio_library.character_image_request", new=image_options), patch(
                "creator_control.studio_media.generate_image", side_effect=generate), patch.object(
                studio.window, "job", side_effect=run_now):
            library.location_image.click()
        self.assertEqual(studio.store.jobs(self.project)[0]["state"], "done")
        job = studio.store.jobs(self.project)[0]
        self.assertEqual(job["kind"], "location_reference")
        self.assertEqual(json.loads(job["payload"])["location"], self.location["id"])
        self.assertIs(studio.tabs.currentWidget(), studio.sections["library"])
        self.assertEqual(library.selected_reference(), "station.png")
        state = self.store.project(self.project)[1]
        self.assertEqual(reference_files(state["locations"][0]), [*original_refs, "station.png"])
        self.assertEqual(reference_files(state["characters"][0]), ["old.png"])
