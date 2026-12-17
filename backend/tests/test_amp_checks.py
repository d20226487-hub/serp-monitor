"""Today's AMP domains at the Proxy Checker, on the AMP card (user,
2026-12-15: "show which AMP domains is blocked inside the Today's AMP
section"). Nothing is sent: answers are put in the log directly."""
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import blocks
from app import proxy_checker as pc
from app.db import Base
from app.models import DomainProxyCheckLog, Project
from app.routers.amp_rotator import project_amp_checks

DAY = datetime(2026, 12, 15)


def test_kind_failing_proxies_and_countries():
    out = blocks.amp_checks({
        ("KG", "amp-one.example"): ({"KG - A": "PASS", "KG - B": "FAIL", "KG - C": "TIMEOUT"}, DAY),
        ("KZ", "amp-one.example"): ({"KZ - A": "PASS"}, DAY),
        ("UZ", "amp-two.example"): (None, DAY),
    }, ["KZ", "KG"])
    assert out["geos"] == ["KZ", "KG", "UZ"]
    one = out["checks"]["amp-one.example"]
    # Without a user agent in the key: Google's, as every answer before the choice.
    kg = one["KG"]["google"]
    assert (kg["kind"], kg["failing"], kg["proxies"]) == ("not_pass", ["KG - B", "KG - C"], 3)
    assert one["KZ"]["google"]["kind"] == "pass" and out["checks"]["amp-two.example"]["UZ"]["google"]["kind"] == "unchecked"


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'serp.db'}")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as s:
        yield s


def test_newest_answer_in_the_period_of_todays_amp_domains_only(db, monkeypatch):
    p = Project(name="Example", domains=["site-one.example"], geos=["KG"])
    db.add(p)
    db.commit()
    monkeypatch.setattr(pc, "amp_of", lambda db, pid: {"site-one.example": ["amp-one.example"]})
    monkeypatch.setattr(pc, "send_geos", lambda db, project: ["KG"])

    def log(domain, statuses, hour, day=15):
        db.add(DomainProxyCheckLog(project_id=p.id, geo="KG", domain=domain, statuses=statuses,
                                   checked_at=datetime(2026, 12, day, hour), main_domain="site-one.example"))
    log("amp-one.example", {"KG - A": "FAIL"}, 3)
    log("amp-one.example", {"KG - A": "PASS"}, 9)            # the newest today
    log("amp-one.example", {"KG - A": "FAIL"}, 9, day=14)    # yesterday
    log("amp-old.example", {"KG - A": "FAIL"}, 9)            # not today's AMP domain
    db.commit()
    out = project_amp_checks(p.id, "2026-12-14T19:00:00", "2026-12-15T19:00:00", db)
    assert list(out["checks"]) == ["amp-one.example"]
    assert out["checks"]["amp-one.example"]["KG"]["google"]["kind"] == "pass"
    early = project_amp_checks(p.id, "2026-12-14T19:00:00", "2026-12-15T05:00:00", db)
    assert early["checks"]["amp-one.example"]["KG"]["google"]["failing"] == ["KG - A"]


def test_each_user_agent_has_its_own_newest_answer():
    out = blocks.amp_checks({
        ("KZ", "amp-one.example", "google"): ({"KZ - A": "PASS"}, DAY, "after_run"),
        ("KZ", "amp-one.example", "yandex"): ({"KZ - A": "FAIL"}, DAY, "amp_today"),
    }, ["KZ"])
    kz = out["checks"]["amp-one.example"]["KZ"]
    assert (kz["google"]["kind"], kz["yandex"]["kind"], kz["yandex"]["via"]) == ("pass", "not_pass", "amp_today")
