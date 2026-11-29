"""A CSV upload end to end: read and written a batch at a time (user,
2026-11-29: "Upload: read and write in batches"), and all of it or none."""
import io

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import serp_csv
from app.db import Base
from app.models import Job, JobRun, Project, Result
from app.routers import serp_upload

COUNTRIES = serp_csv.countries_index([("Kazakhstan", "KZ"), ("Kyrgyzstan", "KG")])


@pytest.fixture
def db(monkeypatch):
    # Neither the location mirror nor the app's own settings: this test's
    # countries, and no Proxy Checker.
    monkeypatch.setattr(serp_upload, "_countries", lambda: (COUNTRIES, {"KZ": "Kazakhstan", "KG": "Kyrgyzstan"}))
    monkeypatch.setattr(serp_upload, "auto_after_run", lambda: False)
    # A batch of two, so five rows take three writes.
    monkeypatch.setattr(serp_upload, "WRITE_BATCH", 2)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    # As the app's own sessions: no flush before a query.
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session


def upload(db, project, text, name="serp.csv"):
    file = UploadFile(file=io.BytesIO(text.encode("utf-8")), filename=name)
    return serp_upload.upload_serp_csv(project.id, BackgroundTasks(), file, "google", "mobile", None, 0, db)


def project(db):
    p = Project(name="Example", domains=["site-one.example"], geos=["KZ"])
    db.add(p)
    db.commit()
    return p


FILE = """Keywords;GEO;Domain / URL;Position
casino;Kazakhstan;https://site-one.example/a;1
casino;Kazakhstan;site-two.example;2
casino;Kazakhstan;–;3
bonus;Kyrgyzstan;https://site-one.example/b;12
bonus;Kazakhstan;https://site-one.example/c;4
slots;Atlantis;https://site-one.example/d;1
slots;Kazakhstan;https://site-one.example/e;first
"""


def test_every_row_is_written_and_the_run_says_what_the_file_held(db):
    p = project(db)
    got = upload(db, p, FILE)
    rows = db.query(Result).filter(Result.run_id == got["run_id"]).order_by(Result.id).all()
    assert [(r.keyword, r.country_code, r.domain, r.position) for r in rows] == [
        ("casino", "kz", "site-one.example", 1), ("casino", "kz", "site-two.example", 2),
        ("bonus", "kg", "site-one.example", 12), ("bonus", "kz", "site-one.example", 4),
    ]
    assert {r.location for r in rows} == {"Kazakhstan", "Kyrgyzstan"}
    assert (got["rows"], got["queries"], got["keywords"], got["geos"]) == (4, 3, 2, {"KG": 1, "KZ": 3})
    assert (got["empty"], got["unknown_geos"], got["bad_total"]) == (1, {"Atlantis": 1}, 1)
    assert got["bad"] == [{"line": 8, "why": "position is not a number: 'first'"}]
    run = db.get(JobRun, got["run_id"])
    assert (run.queries_total, run.queries_done) == (3, 3)
    assert run.upload["rows"] == 4 and run.upload["file_name"] == "serp.csv" and run.upload["geos"] == {"KG": 1, "KZ": 3}
    job = db.get(Job, got["job_id"])
    assert (sorted(job.keywords), job.top_n) == (["bonus", "casino"], 12)
    assert (p.geos, got["geos_added"]) == (["KZ", "KG"], ["KG"])


def test_a_file_without_a_column_leaves_nothing_behind(db):
    p = project(db)
    with pytest.raises(HTTPException) as e:
        upload(db, p, "Keywords;GEO;Position\ncasino;Kazakhstan;1\n")
    assert e.value.status_code == 400 and "domain/url" in e.value.detail
    assert (db.query(Job).count(), db.query(JobRun).count(), db.query(Result).count()) == (0, 0, 0)


def test_a_file_with_nothing_to_keep_leaves_nothing_behind(db):
    p = project(db)
    with pytest.raises(HTTPException) as e:
        upload(db, p, "Keywords;GEO;Domain / URL;Position\ncasino;Atlantis;https://site-one.example/;1\n")
    assert e.value.status_code == 400 and e.value.detail["unknown_geos"] == {"Atlantis": 1}
    assert (db.query(Job).count(), db.query(JobRun).count(), db.query(Result).count()) == (0, 0, 0)


def test_a_file_of_unreadable_rows_keeps_twenty_and_counts_them_all(db):
    p = project(db)
    text = "Keywords;GEO;Domain / URL;Position\n" + "".join(
        f"casino;Kazakhstan;https://site-one.example/{i};x\n" for i in range(50)) + "casino;Kazakhstan;site-one.example;1\n"
    got = upload(db, p, text)
    assert (got["rows"], got["bad_total"], len(got["bad"])) == (1, 50, 20)
