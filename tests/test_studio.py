import base64
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from creator_control.chat import ChatService, KEY_NAME
from creator_control.db import Database
from creator_control.film_scenes import new_scene, shift_scene
from creator_control.studio import (CARD_FIELDS, apply_stage, create_shot, prompt_fields, run_project_ideas,
                                    saved_ideas, shot_prompt)
from creator_control.studio_images import GEMINI_KEY, NANO_BANANA_MODEL, OPENAI_IMAGE_MODEL
from creator_control.studio_media import export_animatic, generate_image, local_quality, project_folder
from creator_control.studio_store import StudioStore
from creator_control.tools import probe, program, run
from creator_control.ui.main import Window
from creator_control.ui.studio_guide import SECTIONS, StudioGuide
from creator_control.ui.prompt_sources import IdeaDialog
from tests.test_chat import answer
from tests.test_core import MemoryVault


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(directory.cleanup)
        self.db = Database(Path(directory.name) / "studio.sqlite3")
        self.store = StudioStore(self.db)
        self.id = self.store.create("Радиосигнал", {"замысел": "Письмо из космоса", "визуальный стиль": "Синий час",
                                                  "формат и длительность": "16:9, 24 секунды"})
        self.revision, self.state = self.store.project(self.id)

    def test_project_context_and_versions(self):
        headers = CARD_FIELDS["characters"]
        cards = {key: [] for key in CARD_FIELDS}
        cards["characters"].append(dict.fromkeys(headers, "Паспорт") | {"name": "Алиса", "wardrobe": "Синий плащ"})
        state = apply_stage(self.state, "art", cards)
        state["characters"][0]["locked"] = True
        state = apply_stage(state, "shots", {"shots": [{"name": "Вход", "scene": "Лаборатория", "seconds": 11,
                                                        "description": "Свет от монитора", "characters": ["Алиса"]}]})
        state["script"] = "Алиса находит сигнал."
        self.assertIn("Синий плащ", prompt_fields(state)["зафиксированные детали"])
        self.assertIn("Алиса", prompt_fields(state)["материал сцены"])
        shot = state["shots"][0]
        self.assertIn("Character Lock", shot_prompt(state, shot, "OpenAI GPT Image")[0])
        self.assertIn("10 с", shot_prompt(state, shot, "Runway Gen-4.5")[0])
        self.assertFalse(shot_prompt(state, shot, "Runway Gen-4.5")[1])
        self.assertIn("face drift", shot_prompt(state, shot, "Stable Diffusion")[1])
        self.store.save(self.id, self.revision, state, "Добавлен сценарий")
        with self.assertRaisesRegex(ValueError, "Проект изменился"):
            self.store.save(self.id, self.revision, state, "Устаревшая версия")
        self.store.undo(self.id)
        self.assertFalse(self.store.project(self.id)[1]["shots"])
        self.store.undo(self.id, redo=True)
        self.assertEqual(self.store.project(self.id)[1]["shots"], state["shots"])
        self.assertEqual(len(self.store.versions(self.id)), 4)

    def test_queue_isolation_recovery_and_retry(self):
        image, script = self.store.enqueue(self.id, [("image", {}), ("script", {})])
        claimed = self.store.claim(self.id, [script])
        self.assertEqual(claimed["id"], script)
        self.assertIsNone(self.store.claim(self.id))
        self.store.recover()
        self.assertEqual(self.store.jobs(self.id)[0]["state"], "interrupted")
        self.store.requeue(script)
        now = self.store.claim(self.id, [script])
        self.store.complete(now, self.revision, self.state | {"script": "Версия 1"}, "Сценарий готов")
        self.store.cancel(image)
        self.assertEqual([j["state"] for j in self.store.jobs(self.id)], ["done", "cancelled"])
        self.assertEqual(self.store.project(self.id)[1]["script"], "Версия 1")

    def test_real_export_from_frames_audio_and_subtitles(self):
        directory = os.environ.get("CCC_FFMPEG_DIR", "")
        if not directory:
            try:
                program(directory, "ffmpeg.exe")
                program(directory, "ffprobe.exe")
            except ValueError:
                self.skipTest("FFmpeg/FFprobe not installed. Set CCC_FFMPEG_DIR to test an external installation.")
        folder = project_folder(self.db, self.id)
        image = QImage(320, 180, QImage.Format.Format_RGB32)
        image.fill(0xFF2F5290)
        self.assertTrue(image.save(str(folder / "frame.png")))
        with wave.open(str(folder / "dialogue.wav"), "wb") as file:
            file.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            file.writeframes(b"\0" * 16000)
        state = self.state | {
            "shots": [create_shot("Вход") | {"active": "frame.png", "seconds": 0.6, "trailer": True},
                      create_shot("Сигнал") | {"active": "frame.png", "seconds": 0.6}],
            "clips": [{"track": "Диалоги", "start": 0.1, "seconds": 0.5, "file": "dialogue.wav", "text": ""},
                      {"track": "Субтитры", "start": 0.3, "seconds": 0.6, "file": "", "text": "Я слышу тебя."}],
        }
        rendered = folder / export_animatic(folder, state, directory)
        track = probe(rendered, directory)
        self.assertAlmostEqual(track["seconds"], 1.2, delta=0.07)
        self.assertEqual(track["audio"], "aac")
        self.assertIn("Я слышу тебя.", rendered.with_suffix(".srt").read_text(encoding="utf-8"))
        teaser = folder / export_animatic(folder, state, directory, subset="teaser")
        self.assertAlmostEqual(probe(teaser, directory)["seconds"], 0.6, delta=0.07)
        self.assertIn("1280×720", local_quality(teaser, directory, "16:9"))

    def test_batch_import_and_export_preserve_original_clip_audio(self):
        directory = os.environ.get("CCC_FFMPEG_DIR", "")
        try:
            ffmpeg = program(directory, "ffmpeg.exe")
            program(directory, "ffprobe.exe")
        except ValueError:
            if directory:
                raise
            self.skipTest("FFmpeg/FFprobe not installed.")
        root = self.db.path.parent
        image_path = root / "Заставка.png"
        image = QImage(320, 180, QImage.Format.Format_RGB32)
        image.fill(0xFF2F5290)
        self.assertTrue(image.save(str(image_path)))
        clip = root / "Клип.mp4"
        run(ffmpeg, ["-v", "error", "-f", "lavfi", "-i", "color=s=320x180:r=30",
                     "-f", "lavfi", "-i", "sine=frequency=440", "-t", "0.5",
                     "-c:v", "libx264", "-c:a", "aac", clip])

        self.db.settings({"ffmpeg": directory})
        window = Window(self.db, MemoryVault())
        self.addCleanup(window.close)
        errors = []
        window.error = errors.append
        window.navigate("studio")
        studio = window.page("studio")
        self.assertEqual(studio.next_button.text(), "Добавить файлы")
        with patch("creator_control.ui.studio.QFileDialog.getOpenFileNames",
                   return_value=([str(clip), str(image_path)], "")):
            studio.next_button.click()
        self.assertTrue(QThreadPool.globalInstance().waitForDone(20_000))
        self.app.processEvents()
        self.assertIsNone(window.worker)
        self.assertEqual(errors, [])
        self.assertEqual([shot["name"] for shot in studio.state["shots"]], ["Клип", "Заставка"])
        self.assertEqual(studio.next_button.text(), "К экспорту")
        self.assertAlmostEqual(studio.state["shots"][0]["seconds"], 0.5, delta=0.07)
        self.assertTrue(studio.keep_audio.isChecked())
        studio.next_button.click()
        studio.export("film")
        self.assertTrue(QThreadPool.globalInstance().waitForDone(20_000))
        self.app.processEvents()
        self.assertIsNone(window.worker)
        self.assertEqual(errors, [])
        result = studio.folder() / studio.output_file()
        self.assertEqual(probe(result, directory)["audio"], "aac")

    def test_feature_exports_ordered_chapters_and_separate_scene_in_full_hd(self):
        directory = os.environ.get("CCC_FFMPEG_DIR", "")
        try:
            ffprobe = program(directory, "ffprobe.exe")
            program(directory, "ffmpeg.exe")
        except ValueError:
            if directory:
                raise
            self.skipTest("FFmpeg/FFprobe not installed.")
        folder = project_folder(self.db, self.id)
        first, second = new_scene("Вступление"), new_scene("Финал #1")
        state = self.state | {"resolution": "1080p", "scenes": [first, second]}
        frame = QImage(320, 180, QImage.Format.Format_RGB32)
        frame.fill(0xFF375489)
        self.assertTrue(frame.save(str(folder / "hero.png")))
        for scene in (first, second):
            state["shots"].append(create_shot(scene["name"]) | {
                "scene": scene["name"], "active": "hero.png", "seconds": 0.3})
        self.assertTrue(shift_scene(state, second["id"], -1))
        result = folder / export_animatic(folder, state, directory)
        chapters = json.loads(run(ffprobe, ["-v", "error", "-show_chapters", "-of", "json", result]))["chapters"]
        self.assertEqual([chapter["tags"]["title"] for chapter in chapters], ["Финал #1", "Вступление"])
        self.assertAlmostEqual(float(chapters[1]["start_time"]), 0.3, delta=0.01)
        info = probe(result, directory)
        self.assertEqual((info["width"], info["height"]), (1920, 1080))
        scene = folder / export_animatic(folder, state, directory, subset="scene", scene_name=first["name"])
        self.assertAlmostEqual(probe(scene, directory)["seconds"], 0.3, delta=0.04)

    def test_image_providers_preserve_reference_and_return_saved_frame(self):
        folder = project_folder(self.db, self.id)
        picture = QImage(160, 90, QImage.Format.Format_RGB32)
        picture.fill(0xFF243247)
        portrait = folder / "reference.png"
        self.assertTrue(picture.save(str(portrait)))
        encoded = base64.b64encode(portrait.read_bytes()).decode("ascii")
        character = dict.fromkeys(CARD_FIELDS["characters"], "") | {
            "id": "person", "name": "Алиса", "locked": True, "reference": portrait.name}
        shot = create_shot("Лунная станция") | {"characters": [character["id"]]}
        state = self.state | {"characters": [character], "resolution": "1080p"}
        vault = MemoryVault({KEY_NAME: "mock-openai", GEMINI_KEY: "mock-gemini"})
        http = Mock()
        service = ChatService(self.db, vault, http)
        http.json.return_value = {"status": "completed", "steps": [
            {"type": "thought", "content": [{"type": "image", "data": "ignored"}]},
            {"type": "model_output", "content": [{"type": "image", "data": encoded}]},
        ]}
        filename = generate_image(service, folder, state, shot, provider="gemini")
        self.assertEqual((folder / filename).read_bytes(), portrait.read_bytes())
        request = http.json.call_args.kwargs
        self.assertEqual(request["headers"]["x-goog-api-key"], "mock-gemini")
        self.assertEqual(request["json"]["model"], NANO_BANANA_MODEL)
        self.assertEqual(request["json"]["response_format"]["aspect_ratio"], "16:9")
        self.assertEqual(request["json"]["response_format"]["image_size"], "2K")
        self.assertIn("Алиса", request["json"]["input"][0]["text"])
        self.assertEqual(request["json"]["input"][1]["data"], encoded)
        http.json.return_value = {"data": [{"b64_json": encoded}]}
        filename = generate_image(service, folder, state, shot, provider="openai", custom_prompt="Режиссёрская правка")
        self.assertTrue((folder / filename).is_file())
        self.assertTrue(http.json.call_args.args[1].endswith("/images/edits"))
        request = http.json.call_args.kwargs
        self.assertEqual(request["data"]["model"], OPENAI_IMAGE_MODEL)
        self.assertEqual(request["data"]["prompt"], "Режиссёрская правка")

    def test_guided_steps_open_actual_tabs_and_describe_tools(self):
        window = Window(self.db, MemoryVault())
        self.addCleanup(window.close)
        window.error = self.fail
        window.navigate("studio")
        studio = window.page("studio")
        self.assertEqual(list(studio.sections), list(SECTIONS))
        for index, (title, tip) in enumerate(SECTIONS.values()):
            self.assertEqual(studio.tabs.tabText(index), f"{index + 1}. {title}")
            self.assertEqual(studio.tabs.tabToolTip(index), tip)
        self.assertTrue(all(button.toolTip() for button in studio.findChildren(QPushButton)))

        def jump_to_timeline(guide):
            self.assertIsInstance(guide, StudioGuide)
            self.assertEqual(guide.steps.count(), 7)
            guide.route.setCurrentIndex(guide.route.findData("short"))
            self.assertEqual(guide.steps.count(), 7)
            guide.steps.setCurrentRow(4)
            guide.forward.click()
            self.assertIn("Шаг 6 из 7", guide.title.text())
            self.assertEqual(guide.destination, "timeline")
            return QDialog.DialogCode.Accepted

        studio.pro.setCurrentIndex(0)
        with patch.object(StudioGuide, "exec", new=jump_to_timeline):
            studio.show_guide()
        self.assertIs(studio.tabs.currentWidget(), studio.sections["timeline"])
        self.assertEqual(studio.pro.currentIndex(), 0)
        self.assertIn("Шаг 6 из 7", studio.step_title.text())
        self.assertIn("По желанию", studio.step_title.text())
        studio.step_forward.click()
        self.assertIs(studio.tabs.currentWidget(), studio.sections["export"])
        self.assertIn("Шаг 7 из 7", studio.step_title.text())

    def test_paste_script_and_save_on_project_switch(self):
        second = self.store.create("Другой фильм")
        window = Window(self.db, MemoryVault())
        self.addCleanup(window.close)
        errors = []
        window.error = errors.append
        window.navigate("studio")
        studio = window.page("studio")
        studio.select_project(self.id)
        studio.open_script()
        editor = studio.screenplay.editor
        self.assertIs(studio.documents.currentWidget(), studio.screenplay)
        self.assertFalse(editor.isReadOnly())
        screenplay = "СЦЕНА 1. ВОКЗАЛ\n\nАЛИСА\nТы тоже слышишь сигнал?"
        clipboard = QApplication.clipboard()
        previous = clipboard.text()
        try:
            clipboard.setText(screenplay)
            button = next(item for item in studio.screenplay.findChildren(QPushButton) if item.text() == "Вставить текст")
            button.click()
        finally:
            clipboard.setText(previous)
        studio.select_project(second)
        self.assertEqual(self.store.project(self.id)[1]["script"], screenplay)
        self.assertEqual(editor.toPlainText(), "")
        studio.select_project(self.id)
        self.assertEqual(editor.toPlainText(), screenplay)
        self.assertIn("сигнал", prompt_fields(studio.state)["материал сцены"])
        state_before_edit = studio.state.copy()
        editor.appendPlainText("ЗАТЕМНЕНИЕ.")
        expected = screenplay + "\nЗАТЕМНЕНИЕ."
        for _ in range(45):
            if self.store.project(self.id)[1]["script"] == expected:
                break
            QTest.qWait(50)
        self.assertEqual(self.store.project(self.id)[1]["script"], expected)
        studio.save(state_before_edit | {"promo": "Тизер"}, "Сохранён тизер")
        self.assertEqual(self.store.project(self.id)[1]["script"], expected)
        studio.undo(False)
        self.assertEqual(studio.screenplay.editor.toPlainText(), expected)
        studio.undo(False)
        self.assertEqual(studio.screenplay.editor.toPlainText(), screenplay)
        self.assertEqual(errors, [])

    def test_import_screenplay_and_use_independent_project_model(self):
        vault = MemoryVault({KEY_NAME: "mock-openai-key"})
        window = Window(self.db, vault)
        self.addCleanup(window.close)
        errors = []
        window.error = errors.append
        window.confirm = lambda *_: True
        window.navigate("studio")
        studio = window.page("studio")
        studio.open_script()
        source = self.db.path.parent / "Мой сценарий.txt"
        source.write_bytes("ИНТ. КАБИНЕТ\n\nНа столе лежит письмо.".encode("cp1251"))
        with patch("creator_control.ui.screenplay.QFileDialog.getOpenFileName", return_value=(str(source), "")):
            studio.screenplay.import_file()
        self.assertIn("письмо", self.store.project(self.id)[1]["script"])
        self.assertGreaterEqual(studio.ai_model.findText("gpt-6.2-sol"), 0)
        studio.ai_model.setCurrentText("gpt-6.2-astra")
        http = Mock()
        http.json.return_value = answer(json.dumps({"text": "НОВЫЙ СЦЕНАРИЙ"}, ensure_ascii=False))
        studio.service.http = http
        studio.write_script()
        self.assertTrue(QThreadPool.globalInstance().waitForDone(20_000))
        self.app.processEvents()
        self.assertEqual(http.json.call_args.kwargs["json"]["model"], "gpt-6.2-astra")
        self.assertEqual(studio.screenplay.editor.toPlainText(), "НОВЫЙ СЦЕНАРИЙ")
        self.assertEqual(self.db.setting("chat_model", "unset"), "unset")
        studio.undo(False)
        self.assertIn("письмо", studio.screenplay.editor.toPlainText())
        self.assertEqual(errors, [])

    def test_studio_prompts_follow_context_and_keep_manual_edits(self):
        self.db.settings({"studio_active": str(self.id)})
        window = Window(self.db, MemoryVault())
        self.addCleanup(window.close)
        window.error = self.fail
        window.show()
        window.navigate("studio")
        studio = window.page("studio")
        self.assertEqual(studio.identifier, self.id)
        studio.go_to_tab("frames")
        self.app.processEvents()
        studio.show_prompts()
        prompts = window.page("chat").prompt_library
        self.assertEqual(prompts.studio_projects.currentData(), self.id)
        self.assertEqual(prompts.values["замысел"], "Письмо из космоса")
        prompts.update_value("замысел", "Моя ручная правка")
        revision, state = self.store.project(self.id)
        state["brief"]["визуальный стиль"] = "Тёплый контраст"
        self.store.save(self.id, revision, state, "Изменён стиль")
        prompts.fill_from_context()
        self.assertEqual(prompts.values["визуальный стиль"], "Тёплый контраст")
        self.assertEqual(prompts.values["замысел"], "Моя ручная правка")

    def test_ideas_button_requests_model_and_shows_three_results(self):
        vault = MemoryVault()
        vault.put(KEY_NAME, "studio-test-key")
        http = Mock()
        http.json.return_value = answer(json.dumps({"ideas": [
            {"title": f"Идея {n}", "category": "Фантастика", "hook": "Мигает экран",
             "sequence": "Героиня читает сигнал", "style": "Синий", "audience": "Зрители фантастики",
             "seconds": 25, "aspect": "9:16"} for n in range(3)
        ]}, ensure_ascii=False))
        service = ChatService(self.db, vault, http)
        pick = IdeaDialog(None, "gpt-6.1-sol", "Радиосигнал",
                          lambda topic: run_project_ideas(self.store, service, self.id, "gpt-6.1-sol", topic),
                          configured=True)
        pick.generate_button.click()
        for _ in range(100):
            if pick.worker is None:
                break
            QTest.qWait(20)
        self.assertTrue(QThreadPool.globalInstance().waitForDone(2000))
        self.assertIsNone(pick.worker)
        self.assertEqual([source.title for source in pick.generated], ["Идея 0", "Идея 1", "Идея 2"])
        self.assertEqual(http.json.call_args.kwargs["json"]["text"]["format"]["type"], "json_schema")
        self.assertEqual(saved_ideas(self.store.project(self.id)[1]), pick.generated)
        self.assertEqual(self.store.jobs(self.id)[0]["state"], "done")
        pick.close()

    def test_director_passes_context_between_stages_and_leaves_image_queued(self):
        state = self.state | {"mode": "Автоматический"}
        self.store.save(self.id, self.revision, state, "Авторежим")
        image, = self.store.enqueue(self.id, [("image", {})])
        vault = MemoryVault()
        vault.put(KEY_NAME, "studio-test-key")
        window = Window(self.db, vault)
        self.addCleanup(window.close)
        errors = []
        window.error = errors.append
        window.confirm = lambda *_: True
        window.navigate("studio")
        studio = window.page("studio")

        def stages(_service, kind, _model, state, _target):
            if kind == "script":
                return {"text": "Алиса слышит сигнал."}
            if kind == "art":
                self.assertEqual(state["script"], "Алиса слышит сигнал.")
                return {group: [] for group in CARD_FIELDS} | {
                    "characters": [dict.fromkeys(CARD_FIELDS["characters"], "") | {"name": "Алиса"}]}
            if kind == "shots":
                return {"shots": [{"name": "Сигнал", "scene": "Лаборатория",
                                   "characters": [state["characters"][0]["name"]]}]}
            if kind == "sound":
                self.assertEqual(state["shots"][0]["characters"], [state["characters"][0]["id"]])
                return {"text": "Тихий радиошум", "clips": []}
            self.assertEqual(state["sound_plan"], "Тихий радиошум")
            return {"text": "Тизер: первый сигнал"}

        with patch("creator_control.ui.studio.generate_stage", side_effect=stages) as generate:
            studio.director()
            for _ in range(150):
                if window.worker is None and not studio.job_chain:
                    break
                QTest.qWait(20)
            self.assertEqual(generate.call_count, 5)
        self.assertTrue(QThreadPool.globalInstance().waitForDone(2000))
        jobs = {job["id"]: job["state"] for job in self.store.jobs(self.id)}
        self.assertEqual(jobs.pop(image), "queued")
        self.assertEqual(set(jobs.values()), {"done"})
        self.assertEqual(self.store.project(self.id)[1]["promo"], "Тизер: первый сигнал")
        self.assertEqual(errors, [])
