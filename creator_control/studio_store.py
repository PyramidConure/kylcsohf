"""SQLite-backed project snapshots, undo/redo and recoverable generation jobs."""

import json
from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

STUDIO_SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_projects (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, state TEXT NOT NULL,
    revision INTEGER NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS studio_versions (
    id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES studio_projects(id),
    revision INTEGER NOT NULL, action TEXT NOT NULL, state TEXT NOT NULL, stamp TEXT NOT NULL,
    UNIQUE(project_id, revision)
);
CREATE TABLE IF NOT EXISTS studio_jobs (
    id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES studio_projects(id),
    kind TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL,
    stamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS studio_queue ON studio_jobs(project_id,state,id);
PRAGMA user_version=4;
"""

TRACKS = ("Диалоги", "Музыка", "Эффекты", "Субтитры")
ASPECTS = ("16:9", "9:16", "1:1")
RESOLUTIONS = (("HD", "HD"), ("Full HD", "1080p"), ("4K", "4K"))
MAX_CLIP_SECONDS = 12 * 60 * 60


def stamp():
    return datetime.now(UTC).isoformat(timespec="seconds")


def uid():
    return uuid4().hex[:16]


def packed(value):
    return json.dumps(value, ensure_ascii=False)


def new_state(title, brief=None, resolution="HD"):
    brief = dict(brief or {})
    format_hint = brief.get("формат и длительность", "")
    aspect = next((value for value in ASPECTS if value in format_hint), "9:16")
    return {
        "title": title, "brief": brief, "script": "", "sound_plan": "", "promo": "",
        "aspect": aspect, "resolution": resolution, "fps": 30,
        "characters": [], "locations": [], "props": [], "styles": [],
        "shots": [], "scenes": [], "clips": [], "mode": "Ручной", "rate": "", "currency": "USD",
        "undo": [], "redo": [], "exports": [], "covers": [], "review": "", "keep_clip_audio": True,
    }


def video_track(state):
    start = 0.0
    for shot in state["shots"]:
        duration = shot["seconds"]
        yield {"id": shot["id"], "name": shot["name"], "start": start, "seconds": duration, "track": "Видео"}
        start = round(start + duration, 3)


class StudioStore:
    def __init__(self, db):
        self.db = db

    def projects(self):
        return self.db.query("SELECT id,title,revision FROM studio_projects ORDER BY updated DESC,id DESC")

    def create(self, title, brief=None, *, resolution="HD"):
        title = title.strip()[:120]
        if not title:
            raise ValueError("Введите название проекта.")
        state = new_state(title, brief, resolution)
        with self.db.connect() as cx:
            when = stamp()
            body = packed(state)
            identifier = cx.execute(
                "INSERT INTO studio_projects(title,state,revision,updated) VALUES (?,?,1,?)",
                (title, body, when)).lastrowid
            cx.execute("INSERT INTO studio_versions(project_id,revision,action,state,stamp) VALUES (?,1,?,?,?)",
                       (identifier, "Создан проект", body, when))
        return identifier

    def project(self, identifier):
        row = self.db.get("SELECT revision,state FROM studio_projects WHERE id=?", identifier)
        if row is None:
            raise ValueError("Видеопроект не найден.")
        return row["revision"], json.loads(row["state"])

    def versions(self, identifier):
        return self.db.query("SELECT revision,action,stamp FROM studio_versions WHERE project_id=? "
                             "ORDER BY revision DESC", identifier)

    def snapshot(self, identifier, revision):
        row = self.db.get("SELECT state FROM studio_versions WHERE project_id=? AND revision=?", identifier, revision)
        if row is None:
            raise ValueError("Версия не найдена.")
        return json.loads(row["state"])

    def save(self, identifier, revision, state, action, *, record_undo=True):
        state = deepcopy(state)
        if record_undo:
            state["undo"] = (state["undo"] + [revision])[-100:]
            state["redo"] = []
        with self.db.connect() as cx:
            self.write(cx, identifier, revision, state, action)
        return revision + 1

    def write(self, cx, identifier, revision, state, action):
        when, body = stamp(), packed(state)
        updated = cx.execute("UPDATE studio_projects SET title=?,state=?,revision=revision+1,updated=? "
                             "WHERE id=? AND revision=?", (state["title"], body, when, identifier, revision))
        if not updated.rowcount:
            raise ValueError("Проект изменился. Откройте актуальную версию и повторите действие.")
        cx.execute("INSERT INTO studio_versions(project_id,revision,action,state,stamp) VALUES (?,?,?,?,?)",
                   (identifier, revision + 1, action, body, when))

    def undo(self, identifier, *, redo=False):
        head, state = self.project(identifier)
        source, target = ("redo", "undo") if redo else ("undo", "redo")
        if not state[source]:
            raise ValueError("Нет изменений для повтора." if redo else "Нет изменений для отмены.")
        previous = self.snapshot(identifier, state[source].pop())
        previous[source] = state[source]
        previous[target] = (state[target] + [head])[-100:]
        self.save(identifier, head, previous, "Повтор действия" if redo else "Отмена действия", record_undo=False)

    def jobs(self, identifier=None):
        if identifier is None:
            return self.db.query("SELECT j.*,p.title AS project FROM studio_jobs j JOIN studio_projects p "
                                 "ON p.id=j.project_id ORDER BY j.id DESC")
        return self.db.query("SELECT * FROM studio_jobs WHERE project_id=? ORDER BY id DESC", identifier)

    def enqueue(self, identifier, requests):
        with self.db.connect() as cx:
            return [cx.execute("INSERT INTO studio_jobs(project_id,kind,payload,state,detail,stamp) "
                               "VALUES (?,?,?,'queued','',?)",
                               (identifier, kind, packed(payload), stamp())).lastrowid for kind, payload in requests]

    def claim(self, identifier, job_ids=None):
        condition = "" if job_ids is None else " AND id IN (SELECT value FROM json_each(?))"
        args = (stamp(), identifier, packed(job_ids)) if job_ids is not None else (stamp(), identifier)
        with self.db.connect() as cx:
            row = cx.execute("UPDATE studio_jobs SET state='running',stamp=? WHERE id=(SELECT id FROM studio_jobs "
                             "WHERE project_id=? AND state='queued' AND NOT EXISTS (SELECT 1 FROM studio_jobs "
                             "WHERE state='running')" + condition + " ORDER BY id LIMIT 1) RETURNING *", args).fetchone()
        return dict(row) if row else None

    def complete(self, job, revision, state, detail):
        identifier = job["project_id"]
        with self.db.connect() as cx:
            if not cx.execute("UPDATE studio_jobs SET state='done',detail=?,stamp=? WHERE id=? AND state='running'",
                              (detail, stamp(), job["id"])).rowcount:
                raise ValueError("Задача уже завершена или прервана.")
            if state is not None:
                state["undo"] = (state["undo"] + [revision])[-100:]
                state["redo"] = []
                self.write(cx, identifier, revision, state, detail)

    def fail(self, identifier, detail):
        with self.db.connect() as cx:
            cx.execute("UPDATE studio_jobs SET state='failed',detail=?,stamp=? WHERE id=? AND state='running'",
                       (detail, stamp(), identifier))

    def requeue(self, identifier):
        with self.db.connect() as cx:
            if not cx.execute("UPDATE studio_jobs SET state='queued',detail='',stamp=? WHERE id=? "
                              "AND state IN ('failed','interrupted','cancelled')", (stamp(), identifier)).rowcount:
                raise ValueError("Повтор доступен для остановленной задачи.")

    def cancel(self, identifier):
        with self.db.connect() as cx:
            if not cx.execute("UPDATE studio_jobs SET state='cancelled',stamp=? WHERE id=? AND state='queued'",
                              (stamp(), identifier)).rowcount:
                raise ValueError("Отменить можно задачу, которая ещё в очереди.")

    def recover(self):
        with self.db.connect() as cx:
            cx.execute("UPDATE studio_jobs SET state='interrupted',detail='Работа была прервана. Повторите вручную.' "
                       "WHERE state='running'")
