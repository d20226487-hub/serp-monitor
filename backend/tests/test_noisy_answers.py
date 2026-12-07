"""An answer with other text before its JSON (2026-12-07: the Proxy Checker's
disk was full, and it put PHP warnings in front of every answer). It was taken
for no answer — counted as a send that went through, recording nothing."""
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import error_log
from app import proxy_checker as pc
from app.db import Base
from app.models import DomainProxyCheckLog, ErrorGroup, Project, ToolDelivery

NOISE = '<br />\n<b>Warning</b>:  file_put_contents(/var/www/logs/checks/p1_1.log): Failed to open stream: No space left on device in <b>/var/www/src/CheckService.php</b> on line <b>568</b><br />\n' * 12
ANSWER = '{"a.example":{"KZ - Provider A":"PASS","KZ - Provider B":"FAIL"},"b.example":{"KZ - Provider A":"PASS"}}'
WHEN = datetime(2026, 12, 7, 10, 49)


def reply(text, code=200):
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(code, text=text)))


def send(text, code=200):
    with reply(text, code) as client:
        return pc.send_one("https://checker.invalid/api", "t" * 12, "KZ", ["a.example", "b.example"], client)


@pytest.mark.parametrize("text,data,noise", [
    (ANSWER, True, ""),
    (NOISE + ANSWER, True, "No space left on device"),
    (NOISE + ANSWER + "\n  ", True, "No space"),
    ("<html>{not json} " + ANSWER, True, "not json"),
    (NOISE, False, ""),
    (NOISE + ANSWER[:-5], False, ""),                    # cut short: nothing is guessed
    (ANSWER + "<br /> trailing", False, ""),             # JSON that does not end the answer
    ("[1, 2]", False, ""),
])
def test_the_json_that_ends_an_answer(text, data, noise):
    got, before = pc.answer_json(text)
    assert isinstance(got, dict) == data
    assert noise in before


def test_a_noisy_answer_is_read_and_the_noise_is_kept_short():
    sent = send(NOISE + ANSWER)
    assert sent.ok and set(sent.data) == {"a.example", "b.example"}
    assert sent.noise.startswith("Warning : file_put_contents(") and len(sent.noise) <= 300 and "<b>" not in sent.noise


def test_ok_with_nothing_readable_is_not_a_send_that_went_through():
    sent = send(NOISE)
    assert (sent.ok, sent.status_code, sent.data) == (False, 200, None)
    assert sent.excerpt.startswith("the answer is not the JSON expected: Warning")
    assert send("Forbidden", 403)[:3] == (False, 403, "Forbidden")     # a refusal stays a refusal


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(pc, "connection", lambda: {"url": "https://checker.invalid/api", "token": "t" * 12})
    with sessionmaker(bind=engine)() as s:
        s.add(Project(id=1, name="P", domains=["a.example", "b.example"]))
        s.commit()
        yield s


def deliver(db, text, monkeypatch, code=200):
    real = pc.send_one
    monkeypatch.setattr(pc, "send_one", lambda url, token, geo, domains, _client=None, **k: real(url, token, geo, domains, reply(text, code), **k))
    return pc.deliver(db, db.get(Project, 1), {"KZ": ["a.example", "b.example"]}, trigger="manual")


def test_a_send_records_what_a_noisy_answer_says_and_says_the_checker_is_unwell(db, monkeypatch):
    seen = []
    monkeypatch.setattr(pc.log, "error", lambda msg, *a, **k: seen.append(msg % a))
    (row,) = deliver(db, NOISE + ANSWER, monkeypatch)
    assert row.ok
    got = {c.domain: c.statuses for c in db.query(DomainProxyCheckLog)}
    assert got == {"a.example": {"KZ - Provider A": "PASS", "KZ - Provider B": "FAIL"}, "b.example": {"KZ - Provider A": "PASS"}}
    assert seen and "No space left on device" in seen[0]


def test_on_the_errors_page_that_is_one_row_however_many_sends(db, monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/e.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(error_log, "SessionLocal", sessionmaker(bind=engine))
    error_log.start()
    try:
        for _ in range(3):
            deliver(db, NOISE.replace("p1_1", f"p{_}_9") + ANSWER, monkeypatch)
    finally:
        error_log.stop()
    with sessionmaker(bind=engine)() as s:
        (g,) = s.query(ErrorGroup).all()
    assert g.count == 3 and "No space left on device" in g.message


def test_a_send_that_could_not_be_read_is_a_failed_one(db, monkeypatch):
    (row,) = deliver(db, NOISE, monkeypatch)
    assert (row.ok, row.status_code) == (False, 200) and db.query(DomainProxyCheckLog).count() == 0


def kept(db, text, at=WHEN, **over):
    d = ToolDelivery(**{**dict(tool=pc.TOOL, project_id=1, trigger="daily", geo="KZ", domains=["a.example", "b.example"],
                               ok=True, status_code=200, response=text[:300],
                               response_raw="HTTP/1.1 200 OK\ncontent-type: text/html\n\n" + text,
                               duration_ms=4000, sent_at=at), **over})
    db.add(d)
    db.commit()
    return d.id


def test_what_was_missed_is_read_again_once_dated_when_it_came(db):
    missed = kept(db, NOISE + ANSWER)
    clean = kept(db, ANSWER)                               # read when it came: not ours to touch
    cut = kept(db, NOISE + ANSWER[:-9])
    refused = kept(db, NOISE + ANSWER, status_code=403, ok=False)
    assert pc.reread_answers(db) == 2
    rows = db.query(DomainProxyCheckLog).all()
    assert {r.delivery_id for r in rows} == {missed}
    assert all(r.checked_at == WHEN + timedelta(seconds=4) for r in rows)
    assert pc.reread_answers(db) == 0                      # not twice
    assert {i: db.get(ToolDelivery, i).ok for i in (missed, clean, cut, refused)} == {
        missed: True, clean: True, cut: True, refused: False}


def test_it_is_read_again_before_the_answer_is_cleared(db, monkeypatch):
    monkeypatch.setattr(pc, "SessionLocal", lambda: db)
    monkeypatch.setattr(pc, "compact_if_worth_it", lambda _db: False)
    kept(db, NOISE + ANSWER, at=datetime.now() - timedelta(days=40))
    monkeypatch.setattr(db, "close", lambda: None)
    pc.drop_old_exchanges_tick()
    assert db.query(DomainProxyCheckLog).count() == 2
    assert db.query(ToolDelivery).one().response_raw is None
