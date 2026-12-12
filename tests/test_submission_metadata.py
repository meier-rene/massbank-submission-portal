import io
import csv
import os
import re
import runpy
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from fastapi.staticfiles import StaticFiles
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import GeneratedRecord, Submission, UploadedFile
from app.db.session import get_db
from app.github_tools import git_manager
from app.massbank.csv_precheck import precheck_csv
from app.massbank.record_generator import generate_record, generate_records_from_csv
from app.massbank.structure import complete_structure
from app.routes import submission as submission_routes


CSV = (
    "accession,name,inchikey,ms_type,ms_ion_mode,ms_collision_energy,"
    "precursor_mz,precursor_type_adduct,peaks,base_peak_intensity,"
    "authors,license,instrument_type,copyright,publication,project,smiles,inchi,instrument\n"
    "001,Example,OKKJLVBELUTLKV-UHFFFAOYSA-N,MS2,POSITIVE,20,100,[M+H]+,100;20,20,"
    'CSV Author,CSV License,CSV Type,CSV Copyright,CSV Publication,CSV Project,CO,"InChI=1S/CH4O/c1-2/h2H,1H3",CSV Instrument\n'
)


class SubmissionMetadataTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        self.addCleanup(self.engine.dispose)
        Submission.__table__.create(self.engine)
        UploadedFile.__table__.create(self.engine)
        GeneratedRecord.__table__.create(self.engine)
        self.app = FastAPI()
        self.app.include_router(submission_routes.router)
        self.app.mount("/static", StaticFiles(directory="app/static"), name="static")

        @self.app.middleware("http")
        async def authenticate(request: Request, call_next):
            request.scope["session"] = {"github_user": {"username": "testuser"}}
            return await call_next(request)

        def db_override():
            with Session(self.engine) as db:
                yield db

        self.app.dependency_overrides[get_db] = db_override
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_form_values_persist_and_drive_generated_records(self):
        data = {
            "contributor": "TEST",
            "authors": "Form Author\nSecond Author",
            "license": "CC BY",
            "copyright": "Form Copyright",
            "publication": "Form Publication",
            "project": "Form Project",
            "submission_notes": "Please review",
            "contact_email": "test@example.org",
            "column_name": "Form Column",
            "flow_gradient": "10-90%",
            "flow_rate": "0.2 mL/min",
            "solvent_a": "Water",
            "solvent_b": "Methanol",
        }
        with patch.object(submission_routes, "UPLOADS_DIR", Path(self.tmp.name)):
            response = self.client.post(
                "/upload/precheck", data=data, files={"csv_file": ("data.csv", CSV, "text/csv")},
                follow_redirects=False,
            )
        self.assertEqual(response.status_code, 303)

        with Session(self.engine) as db:
            submission = db.scalars(select(Submission)).one()
            for name, value in data.items():
                self.assertEqual(getattr(submission, name), value, name)
            self.assertEqual(submission.status, "precheck_passed")
            csv_path = db.scalars(select(UploadedFile.stored_path)).one()
            with patch("app.massbank.record_generator.generate_splash", return_value="splash-test"), \
                 patch("app.massbank.record_generator.get_pubchem_data_by_inchikey", return_value={}):
                paths = generate_records_from_csv(csv_path, Path(self.tmp.name) / "records", submission, db)
            record = paths[0].read_text()

        for expected in (
            "AUTHORS: Form Author Second Author",
            "LICENSE: CC BY",
            "COPYRIGHT: Form Copyright",
            "PUBLICATION: Form Publication",
            "PROJECT: Form Project",
            "RECORD_TITLE: Example; CSV Type;",
            "AC$INSTRUMENT: CSV Instrument",
            "AC$INSTRUMENT_TYPE: CSV Type",
            "AC$CHROMATOGRAPHY: COLUMN_NAME Form Column",
            "AC$CHROMATOGRAPHY: FLOW_GRADIENT 10-90%",
            "AC$CHROMATOGRAPHY: FLOW_RATE 0.2 mL/min",
            "AC$CHROMATOGRAPHY: SOLVENT A Water",
            "AC$CHROMATOGRAPHY: SOLVENT B Methanol",
        ):
            self.assertIn(expected, record)
        self.assertNotIn("CSV Author", record)
        self.assertNotIn("AC$CHROMATOGRAPHY: RETENTION_TIME", record)
        self.assertNotIn("AC$MASS_SPECTROMETRY: IONIZATION", record)
        self.assertNotIn("AC$MASS_SPECTROMETRY: FRAGMENTATION_MODE", record)

    def test_measurement_values_are_per_record_not_shared(self):
        submission = Submission(
            contributor="TEST", authors="Shared Author", license="CC BY",
            instrument_name="Legacy Instrument", instrument_type="Legacy Type",
            ionization_method="Legacy Ionization", fragmentation_mode="Legacy Fragmentation",
            column_name="Legacy Column", flow_gradient="Legacy Gradient", flow_rate="Legacy Rate",
            solvent_a="Legacy A", solvent_b="Legacy B",
        )
        for index in (1, 2):
            with self.subTest(index=index):
                row = next(csv.DictReader(io.StringIO(CSV)))
                row.update({
                    "instrument": f"Instrument {index}", "instrument_type": f"Type {index}",
                    "ms_ionization": f"Ionization {index}", "ms_fragmentation_mode": f"Fragmentation {index}",
                    "chromatography_column_name": f"Column {index}", "flow_gradient": f"Gradient {index}",
                    "flow_rate": f"Rate {index}", "solvent_a": f"Solvent A {index}", "solvent_b": f"Solvent B {index}",
                })
                with patch("app.massbank.record_generator.generate_splash", return_value="splash-test"):
                    record = generate_record(row, submission=submission)
                for expected in (
                    "AUTHORS: Shared Author", "LICENSE: CC BY",
                    f"RECORD_TITLE: Example; Type {index};",
                    f"AC$INSTRUMENT: Instrument {index}",
                    f"AC$INSTRUMENT_TYPE: Type {index}",
                    f"AC$MASS_SPECTROMETRY: IONIZATION Ionization {index}",
                    f"AC$MASS_SPECTROMETRY: FRAGMENTATION_MODE Fragmentation {index}",
                    f"AC$CHROMATOGRAPHY: COLUMN_NAME Column {index}",
                    f"AC$CHROMATOGRAPHY: FLOW_GRADIENT Gradient {index}",
                    f"AC$CHROMATOGRAPHY: FLOW_RATE Rate {index}",
                    f"AC$CHROMATOGRAPHY: SOLVENT A Solvent A {index}",
                    f"AC$CHROMATOGRAPHY: SOLVENT B Solvent B {index}",
                ):
                    self.assertIn(expected, record)
                self.assertNotIn("Legacy", record)

    def test_upload_form_asks_for_shared_metadata_and_chromatography_defaults(self):
        with patch.object(submission_routes, "fetch_massbank_contributors", return_value=[]):
            response = self.client.get("/upload")
        self.assertEqual(response.status_code, 200)
        for field in ("authors", "license", "contributor", "copyright", "publication", "project", "contact_email", "submission_notes", "column_name", "flow_gradient", "flow_rate", "solvent_a", "solvent_b"):
            self.assertIn(f'name="{field}"', response.text)
        for field in ("instrument_name", "instrument_type", "ionization_method", "fragmentation_mode"):
            self.assertNotIn(f'name="{field}"', response.text)

    def test_existing_csv_button_downloads_valid_example(self):
        for prefix in ("", "/MassBank-submit"):
            with self.subTest(prefix=prefix):
                app = self.app
                if prefix:
                    app = FastAPI()
                    app.mount(prefix, self.app)
                with TestClient(app) as client, \
                     patch.dict(submission_routes.templates.env.globals, {"base": prefix}), \
                     patch.object(submission_routes, "fetch_massbank_contributors", return_value=[]):
                    page = client.get(f"{prefix}/upload")
                    self.assertEqual(page.status_code, 200)
                    link = re.search(r'href="([^"]+massbank_submission_template.csv)"\s+download', page.text)
                    self.assertIsNotNone(link)
                    response = client.get(link.group(1))
                self.assertEqual(response.status_code, 200)
                self.assertIn("text/csv", response.headers["content-type"])
                path = Path(self.tmp.name) / "download.csv"
                path.write_bytes(response.content)
                result = precheck_csv(path)
                self.assertTrue(result["valid"], result)
                self.assertEqual(result["warnings"], [])
                self.assertEqual(result["row_count"], 2)
                with path.open(newline="") as file:
                    rows = list(csv.DictReader(file))
                with patch("app.massbank.record_generator.generate_splash", return_value="splash-test"):
                    records = [generate_record(row, submission=Submission(contributor="TEST")) for row in rows]
                self.assertIn("ACCESSION: MSBNK-TEST-EXAMPLE001\n", records[0])
                self.assertIn("ACCESSION: MSBNK-TEST-EXAMPLE002\n", records[1])

    def test_chromatography_csv_overrides_defaults_per_field_and_record(self):
        fields = (
            ("COLUMN_NAME", "column_name", "chromatography_column_name"),
            ("FLOW_GRADIENT", "flow_gradient", "flow_gradient"),
            ("FLOW_RATE", "flow_rate", "flow_rate"),
            ("SOLVENT A", "solvent_a", "solvent_a"),
            ("SOLVENT B", "solvent_b", "solvent_b"),
        )
        submission = Submission(**{attribute: f"Default {attribute}" for _, attribute, _ in fields})
        for override in (True, False):
            with self.subTest(override=override):
                row = {"accession": "MSBNK-TEST-001", "smiles": "CO"}
                row.update({key: f"CSV {key}" if override else "  " for _, _, key in fields})
                with patch("app.massbank.record_generator.generate_splash", return_value="splash-test"):
                    record = generate_record(row, submission=submission)
                for label, attribute, key in fields:
                    value = f"CSV {key}" if override else f"Default {attribute}"
                    self.assertIn(f"AC$CHROMATOGRAPHY: {label} {value}\n", record)
        row = {"accession": "MSBNK-TEST-001", "flow_rate": "CSV Rate", "smiles": "CO"}
        with patch("app.massbank.record_generator.generate_splash", return_value="splash-test"):
            record = generate_record(row, submission=submission)
        self.assertIn("AC$CHROMATOGRAPHY: FLOW_RATE CSV Rate\n", record)
        self.assertIn("AC$CHROMATOGRAPHY: COLUMN_NAME Default column_name\n", record)
        self.assertIn("AC$CHROMATOGRAPHY: SOLVENT A Default solvent_a\n", record)

    def test_csv_fallback_without_or_with_blank_submission_values(self):
        row = {
            "accession": "MSBNK-TEST-001", "name": "Example", "authors": "CSV Author",
            "license": "CSV License", "publication": "CSV Publication",
            "instrument_type": "CSV Type", "flow_rate": "CSV Rate",
            "smiles": "CO",
        }
        for submission in (None, Submission(authors="  ", license=None, publication="")):
            with self.subTest(submission=submission), \
                 patch("app.massbank.record_generator.generate_splash", return_value="splash-test"):
                record = generate_record(row, submission=submission)
            self.assertIn("AUTHORS: CSV Author\n", record)
            self.assertIn("LICENSE: CSV License\n", record)
            self.assertIn("PUBLICATION: CSV Publication\n", record)
            self.assertIn("RECORD_TITLE: Example; CSV Type;", record)
            self.assertIn("AC$CHROMATOGRAPHY: FLOW_RATE CSV Rate\n", record)
            self.assertNotIn("AC$CHROMATOGRAPHY: COLUMN_NAME", record)

    def test_additional_chromatography_columns_are_recognized(self):
        path = Path(self.tmp.name) / "data.csv"
        header, row = CSV.splitlines()
        path.write_text(f"{header},flow_gradient,flow_rate,solvent_a,solvent_b\n{row},a,b,c,d\n")
        self.assertEqual(precheck_csv(path)["unknown_fields"], [])

    def test_precursor_mz_can_be_missing_or_empty(self):
        header, row = CSV.splitlines()
        for contents in (
            CSV.replace("precursor_mz,", "").replace("20,100,[M+H]+", "20,[M+H]+"),
            f"{header}\n{row.replace('20,100,[M+H]+', '20,,[M+H]+')}\n",
        ):
            with self.subTest(contents=contents):
                path = Path(self.tmp.name) / "data.csv"
                path.write_text(contents)
                result = precheck_csv(path)
                self.assertTrue(result["valid"], result["errors"])
                self.assertEqual(result["unknown_fields"], [])

    def test_optional_acquisition_fields_can_be_missing_or_empty(self):
        fields = ("ms_collision_energy", "precursor_mz", "precursor_type_adduct")
        for omit in (True, False):
            with self.subTest(omit=omit):
                reader = csv.DictReader(io.StringIO(CSV))
                headers = [field for field in reader.fieldnames if not omit or field not in fields]
                row = next(reader)
                for field in fields:
                    row[field] = ""
                path = Path(self.tmp.name) / "data.csv"
                with path.open("w", newline="") as file:
                    writer = csv.DictWriter(file, fieldnames=headers, extrasaction="ignore")
                    writer.writeheader()
                    writer.writerow(row)
                result = precheck_csv(path)
                self.assertTrue(result["valid"], result["errors"])
                self.assertEqual(result["warnings"], [])
                with patch("app.massbank.record_generator.generate_splash", return_value="splash-test"):
                    record = generate_record(row, submission=Submission(contributor="TEST"))
                self.assertIn("RECORD_TITLE: Example; CSV Type; MS2\n", record)
                self.assertNotIn("COLLISION_ENERGY", record)

    def test_required_record_fields_cannot_be_missing_blank_or_truncated(self):
        for field in ("instrument", "instrument_type"):
            for mode in ("missing", "blank", "truncated"):
                with self.subTest(field=field, mode=mode):
                    reader = csv.DictReader(io.StringIO(CSV))
                    row = next(reader)
                    row.pop(field)
                    path = Path(self.tmp.name) / "data.csv"
                    with path.open("w", newline="") as file:
                        writer = csv.writer(file)
                        writer.writerow([*row] + ([] if mode == "missing" else [field]))
                        writer.writerow([*row.values()] + ([""] if mode == "blank" else []))
                    result = precheck_csv(path)
                    self.assertFalse(result["valid"])
                    self.assertTrue(any(field in error for error in result["errors"]), result)

    def test_structure_completion_from_either_identifier_preserves_stereochemistry(self):
        source = "N[C@@H](C)C(=O)O"
        expected = complete_structure({"smiles": source})
        for row in ({"smiles": source}, {"inchi": expected["inchi"]}):
            with self.subTest(row=row):
                result = complete_structure(row)
                self.assertEqual(result["inchikey"], "QNAYBMKLOCPYGJ-REOHCLBHSA-N")
                self.assertEqual(complete_structure({"smiles": result["smiles"]})["inchikey"], expected["inchikey"])
                self.assertEqual(result["inchi"], expected["inchi"])
                self.assertEqual(result["formula"], "C3H7NO2")
        for row in ({"smiles": "CO"}, {"inchi": "InChI=1S/CH4O/c1-2/h2H,1H3"}):
            with self.subTest(row=row):
                result = complete_structure(row)
                self.assertEqual(result["smiles"], "CO")
                self.assertEqual(result["inchi"], "InChI=1S/CH4O/c1-2/h2H,1H3")
                self.assertEqual(result["inchikey"], "OKKJLVBELUTLKV-UHFFFAOYSA-N")

    def test_precheck_requires_a_valid_consistent_structure(self):
        cases = (
            ({}, "at least one"),
            ({"smiles": "", "inchi": "  "}, "at least one"),
            ({"inchikey": "OKKJLVBELUTLKV-UHFFFAOYSA-N"}, "at least one"),
            ({"smiles": "not-a-smiles"}, "Invalid SMILES"),
            ({"inchi": "not-an-inchi"}, "Invalid InChI"),
            ({"smiles": "CO", "inchi": "InChI=1S/H2O/h1H2"}, "different structures"),
            ({"smiles": "CO", "inchikey": "XLYOFNOQVPJJNP-UHFFFAOYSA-N"}, "does not match"),
        )
        for structure, message in cases:
            with self.subTest(structure=structure):
                row = next(csv.DictReader(io.StringIO(CSV)))
                for field in ("smiles", "inchi", "inchikey"):
                    row.pop(field)
                row.update(structure)
                path = Path(self.tmp.name) / "data.csv"
                with path.open("w", newline="") as file:
                    writer = csv.DictWriter(file, fieldnames=list(row))
                    writer.writeheader()
                    writer.writerow(row)
                result = precheck_csv(path)
                self.assertFalse(result["valid"])
                self.assertTrue(any("Row 2:" in error and message in error for error in result["errors"]), result)

    def test_local_formula_uses_massbank_charge_notation(self):
        for smiles, formula in (("[NH4+]", "[H4N]+"), ("[Ca+2]", "[Ca]2+")):
            with self.subTest(smiles=smiles):
                self.assertEqual(complete_structure({"smiles": smiles})["formula"], formula)

    def test_single_structure_csv_generates_complete_records(self):
        for field, value in (("smiles", "CO"), ("inchi", "InChI=1S/CH4O/c1-2/h2H,1H3")):
            with self.subTest(field=field):
                row = next(csv.DictReader(io.StringIO(CSV)))
                for name in ("smiles", "inchi", "inchikey"):
                    row.pop(name)
                row[field] = value
                path = Path(self.tmp.name) / "data.csv"
                with path.open("w", newline="") as file:
                    writer = csv.DictWriter(file, fieldnames=list(row))
                    writer.writeheader()
                    writer.writerow(row)
                original = path.read_bytes()
                result = precheck_csv(path)
                self.assertTrue(result["valid"], result)
                with patch("app.massbank.record_generator.generate_splash", return_value="splash-test"), \
                     patch("app.massbank.record_generator.get_pubchem_data_by_inchikey", return_value={}) as pubchem:
                    files = generate_records_from_csv(str(path), Path(self.tmp.name) / "records", Submission(contributor="TEST"))
                pubchem.assert_called_once_with("OKKJLVBELUTLKV-UHFFFAOYSA-N", db=None)
                record = files[0].read_text()
                for line in (
                    "CH$SMILES: CO", "CH$IUPAC: InChI=1S/CH4O/c1-2/h2H,1H3",
                    "CH$LINK: INCHIKEY OKKJLVBELUTLKV-UHFFFAOYSA-N",
                    "CH$FORMULA: CH4O", "CH$EXACT_MASS: 32.02621",
                ):
                    self.assertIn(line + "\n", record)
                self.assertEqual(path.read_bytes(), original)

    def test_submission_notes_are_included_in_pull_request(self):
        with patch.object(git_manager, "contributor_exists", return_value=True), \
             patch.object(git_manager.requests, "post") as post:
            post.return_value.status_code = 201
            post.return_value.json.return_value = {"number": 1}
            git_manager.create_pull_request("user", "token", "id", "TEST", "branch", "Review this")
        self.assertIn("### Submission notes\n\nReview this", post.call_args.kwargs["json"]["body"])

    def test_create_pull_request_passes_saved_notes(self):
        with Session(self.engine) as db:
            submission = Submission(
                github_username="testuser", contributor="TEST", submission_notes="Review this",
                status="validation_passed", current_step="Validated", progress_percent=90,
            )
            db.add(submission)
            db.commit()
            submission_id = submission.id

        with patch.object(submission_routes, "get_access_token", return_value="token"), \
             patch.object(submission_routes, "prepare_submission_repo", return_value=(Path(self.tmp.name), "branch")), \
             patch.object(submission_routes, "commit_and_push_submission"), \
             patch.object(submission_routes, "create_pull_request", return_value={"html_url": "https://example.test/pr"}) as create_pr:
            response = self.client.post(f"/submission/{submission_id}/create-pr", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(create_pr.call_args.kwargs["submission_notes"], "Review this")

    def test_download_includes_saved_notes(self):
        record_path = Path(self.tmp.name) / "record.txt"
        record_path.write_text("test record")
        with Session(self.engine) as db:
            submission = Submission(
                github_username="testuser", contributor="TEST", submission_notes="Review this",
                status="validation_passed", current_step="Validated", progress_percent=90,
            )
            db.add(submission)
            db.flush()
            db.add(GeneratedRecord(submission_id=submission.id, accession="MSBNK-TEST-001", file_path=str(record_path)))
            db.commit()
            submission_id = submission.id

        with patch.object(submission_routes, "REPOS_DIR", Path(self.tmp.name)):
            response = self.client.get(f"/submission/{submission_id}/download-records")
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertIn("Submission notes:\nReview this", archive.read("README.txt").decode())

    def test_migration_preserves_existing_submissions(self):
        migration_path = Path(__file__).resolve().parents[1] / "alembic/versions/d16a2a3cb479_add_submission_metadata.py"
        migration = runpy.run_path(str(migration_path))
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE submissions (id INTEGER PRIMARY KEY, authors TEXT)"))
            conn.execute(text("INSERT INTO submissions (id, authors) VALUES (1, 'Existing author')"))
            with Operations.context(MigrationContext.configure(conn)):
                migration["upgrade"]()
            columns = {column["name"] for column in inspect(conn).get_columns("submissions")}
            self.assertTrue({"copyright", "publication", "project", "submission_notes"} <= columns)
            self.assertEqual(conn.execute(text("SELECT authors FROM submissions")).scalar_one(), "Existing author")
            with Operations.context(MigrationContext.configure(conn)):
                migration["downgrade"]()
            self.assertEqual(conn.execute(text("SELECT authors FROM submissions")).scalar_one(), "Existing author")


if __name__ == "__main__":
    unittest.main()
