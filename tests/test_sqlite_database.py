import os
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import GeneratedRecord, Submission, UploadedFile
from app.db.url import database_url
from app.db.session import create_database_engine
from app.auth_store import create_session, delete_session, get_access_token


class SQLiteDatabaseTest(unittest.TestCase):
    def test_default_database_url_uses_runtime_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            runtime_dir = Path(temp_dir) / "runtime"
            with patch.dict(os.environ, {"RUNTIME_DIR": str(runtime_dir)}, clear=True):
                url = database_url()

            self.assertEqual(url, f"sqlite:///{runtime_dir / 'portal.sqlite3'}")
            self.assertTrue(runtime_dir.is_dir())

    def test_postgresql_url_is_rejected(self):
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://localhost/portal"}):
            with self.assertRaisesRegex(RuntimeError, "SQLite"):
                database_url()

    def test_empty_database_migrates_repeatedly_and_supports_portal_data(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "runtime" / "portal.sqlite3"
            url = f"sqlite:///{database_path}"
            with patch.dict(os.environ, {"DATABASE_URL": url, "RUNTIME_DIR": temp_dir}):
                config = Config("alembic.ini")
                command.upgrade(config, "head")
                command.upgrade(config, "head")

            engine = create_database_engine(url)
            self.addCleanup(engine.dispose)
            table_names = set(inspect(engine).get_table_names())
            self.assertTrue({
                "submissions", "uploaded_files", "generated_records", "pubchem_cache",
                "contributor_cache", "portal_sessions", "alembic_version",
            }.issubset(table_names))

            submission_id = uuid.uuid4()
            with Session(engine) as db:
                submission = Submission(
                    id=submission_id,
                    github_username="testuser",
                    contributor="TEST",
                    validation_summary=[{"message": "warning"}],
                    precheck_errors=[{"row": 2, "message": "invalid peak"}],
                )
                db.add(submission)
                db.add(UploadedFile(
                    submission_id=submission_id,
                    original_filename="submission.csv",
                    stored_path="runtime/uploads/submission.csv",
                ))
                db.add(GeneratedRecord(
                    submission_id=submission_id,
                    accession="MSBNK-TEST-1",
                    file_path="runtime/records/record.txt",
                ))
                db.commit()

                stored = db.scalar(select(Submission).where(Submission.id == submission_id))
                self.assertEqual(stored.id, submission_id)
                self.assertEqual(stored.validation_summary, [{"message": "warning"}])
                self.assertEqual(stored.precheck_errors, [{"row": 2, "message": "invalid peak"}])

                with self.assertRaises(IntegrityError):
                    db.add(UploadedFile(
                        submission_id=uuid.uuid4(),
                        original_filename="orphan.csv",
                        stored_path="runtime/uploads/orphan.csv",
                    ))
                    db.commit()
                db.rollback()

                request = SimpleNamespace(session={})
                session_id = create_session(db, "testuser", "github-token")
                request.session["sid"] = session_id
                self.assertEqual(get_access_token(db, request), "github-token")
                delete_session(db, request)
                self.assertIsNone(get_access_token(db, request))


if __name__ == "__main__":
    unittest.main()