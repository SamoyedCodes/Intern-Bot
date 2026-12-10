"""Transactional local state; only credential references enter SQLite."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import traceback
from contextlib import contextmanager
from pathlib import Path

from pydantic import BaseModel, Field

from core.automation.models import ApplicantProfile, ApplicationRun, ApprovedAnswer, now
from core.storage.vault import CredentialVault


class AutomationOptions(BaseModel):
    """Defaults a new application takes (Settings → Automation)."""
    auto_advance: bool = True
    reuse_answers: bool = True
    ai_match: bool = True


class Settings(BaseModel):
    """Desk-wide choices. Each is kept under its own state key (store.put(field name, value)); every default lives here."""
    active_profile: str = "Default"
    automation_options: AutomationOptions = Field(default_factory=AutomationOptions)
    auto_create_accounts: bool = False
    catchall_domain: str = ""
    catchall_format: str = ""


class LocalStore:
    def __init__(self, path="data/intern-bot.sqlite3", vault=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._vault = vault
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS answers (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS opportunities (profile TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(profile,id));
                CREATE TABLE IF NOT EXISTS scout_scans (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL, stage TEXT NOT NULL, note TEXT NOT NULL);
            """)
            if 'detail' not in [column[1] for column in db.execute("PRAGMA table_info(events)")]:
                db.execute("ALTER TABLE events ADD COLUMN detail TEXT NOT NULL DEFAULT ''")
        os.chmod(self.path, 0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    @property
    def vault(self):
        """The credential vault, opened on first use: the keychain is touched only when a credential is needed."""
        if self._vault is None:
            self._vault = CredentialVault()
        return self._vault

    def get(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, json.dumps(value)))

    def settings(self):
        keys = (*Settings.model_fields, "auto_create_workday_accounts")
        with self.connect() as db:
            rows = db.execute(f"SELECT key, value FROM state WHERE key IN ({','.join('?' * len(keys))})", keys).fetchall()
        values = {key: json.loads(value) for key, value in rows}
        # The setting's name from when only Workday accounts were created.
        legacy = values.pop("auto_create_workday_accounts", None)
        values.setdefault("auto_create_accounts", legacy if legacy is not None else False)
        return Settings.model_validate(values)

    def new_run(self, **fields):
        """An application that takes the automation defaults from Settings."""
        options = self.settings().automation_options
        return ApplicationRun(**{"auto_advance": options.auto_advance, "reuse_answers": options.reuse_answers, **fields})

    def profile(self):
        """The active profile."""
        return ApplicantProfile.model_validate(self.get("verified_profile", {}))

    def profiles(self):
        profiles = self.get("profiles", {})
        active = self.settings().active_profile
        profiles[active] = self.get("verified_profile", {})
        return {name: ApplicantProfile.model_validate(value) for name, value in profiles.items()}

    def save_profile(self, name, profile):
        name = name.strip()
        if not name or len(name) > 80:
            raise ValueError("Use a profile name of 1–80 characters.")
        profiles = {k: v.model_dump() for k, v in self.profiles().items()}
        profiles[name] = profile.model_dump()
        with self.connect() as db:
            db.executemany("INSERT OR REPLACE INTO state VALUES (?, ?)", [
                ("profiles", json.dumps(profiles)), ("active_profile", json.dumps(name)),
                ("verified_profile", profile.model_dump_json()),
            ])

    def save_run(self, run: ApplicationRun):
        run.updated_at = now()
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?)", (run.id, run.model_dump_json()))

    def opportunities(self, profile_name=None):
        from core.scout import Opportunity
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM opportunities" + (" WHERE profile=?" if profile_name is not None else ""),
                              (profile_name,) if profile_name is not None else ()).fetchall()
        return [Opportunity.model_validate_json(row[0]) for row in rows]

    def save_opportunity(self, item):
        from core.scout import Opportunity
        with self.connect() as db:
            row = db.execute("SELECT payload FROM opportunities WHERE profile=? AND id=?", (item.profile_name, item.id)).fetchone()
            old = Opportunity.model_validate_json(row[0]) if row else None
            if old:
                item.first_seen = old.first_seen
                if old.published and not item.published:
                    item.published, item.freshness = old.published, old.freshness
                    item.evidence["published"] = old.evidence["published"]
            db.execute("INSERT OR REPLACE INTO opportunities VALUES (?,?,?)", (item.profile_name, item.id, item.model_dump_json()))
        return old is None or (old.freshness == "undated" and item.freshness == "recent")

    def close_opportunity(self, profile_name, item_id):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM opportunities WHERE profile=? AND id=?", (profile_name, item_id)).fetchone()
            if row:
                payload = json.loads(row[0])
                payload["active"] = False
                db.execute("UPDATE opportunities SET payload=? WHERE profile=? AND id=?", (json.dumps(payload), profile_name, item_id))

    def save_scout_report(self, report):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO scout_scans VALUES (?,?)", (report.id, report.model_dump_json()))

    def scout_reports(self, profile_name):
        """This profile's scans, newest first."""
        from core.scout import ScanReport
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM scout_scans ORDER BY rowid DESC").fetchall()
        return [r for row in rows if (r := ScanReport.model_validate_json(row[0])).profile_name == profile_name]

    def get_run(self, run_id):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
        return ApplicationRun.model_validate_json(row[0]) if row else None

    def runs(self):
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM runs ORDER BY rowid").fetchall()
        return [ApplicationRun.model_validate_json(row[0]) for row in rows]

    def save_answer(self, answer: ApprovedAnswer):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO answers VALUES (?, ?)", (answer.id, answer.model_dump_json()))

    def answers(self):
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM answers ORDER BY rowid").fetchall()
        return [ApprovedAnswer.model_validate_json(row[0]) for row in rows]


    def delete_answer(self, answer_id):
        with self.connect() as db:
            db.execute("DELETE FROM answers WHERE id=?", (answer_id,))


    def record_event(self, run_id, kind, stage, note="", detail=""):
        """`detail` is for diagnosis (tools/stops.py --detail), never shown in the app. An event recorded while an error is being
        handled also keeps where it was raised."""
        exc = sys.exc_info()[1]
        if isinstance(exc, Exception):  # not a cancellation passing through a finally
            # Frames and the error's type only: its message can quote what was typed into the form (Playwright call logs).
            # ponytail: the handled error's own frames; walk __cause__/__context__ if a wrapped error ever hides the real one.
            detail = "".join(traceback.format_tb(exc.__traceback__)) + type(exc).__name__ + ("\n" + detail if detail else "")
        with self.connect() as db:
            db.execute("INSERT INTO events(run_id,at,kind,stage,note,detail) VALUES (?,?,?,?,?,?)", (run_id, now(), kind, stage, note, detail))

    def events(self, run_id):
        with self.connect() as db:
            rows = db.execute("SELECT at,kind,stage,note,detail FROM events WHERE run_id=? ORDER BY id", (run_id,)).fetchall()
        return [dict(zip(("at", "kind", "stage", "note", "detail"), row)) for row in rows]


    def recent_events(self, run_id, limit):
        with self.connect() as db:
            rows = db.execute("SELECT at,kind,note FROM events WHERE run_id=? ORDER BY id DESC LIMIT ?", (run_id, limit)).fetchall()
        return [dict(zip(("at", "kind", "note"), row)) for row in rows]

    def delete_run(self, run_id):
        self.delete_runs([run_id])

    def delete_runs(self, run_ids):
        keys = [(run_id,) for run_id in run_ids]
        with self.connect() as db:
            db.executemany("DELETE FROM runs WHERE id=?", keys)
            db.executemany("DELETE FROM events WHERE run_id=?", keys)
