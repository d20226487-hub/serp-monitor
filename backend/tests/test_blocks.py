"""The Blocks tab: which domains are in the SERPs, and the status each proxy
gives them (user, 2026-10-06: "understand which domains are blocked and are in
the SERPs" — and "we do not show blocked or not blocked we display the status
by each proxy")."""
from datetime import datetime

from app.blocks import (
    DEMO_NOT_PASS, NOT_PASS, PASS, UNCHECKED, amp_rows, by_ua, counts, demo_statuses, engines_read, in_serps,
    kind_of, not_passing, ordered, overview_list, period_rows, proxies_by_geo,
)
from app.proxy_checker import add_amp, read_answer


def keyed(rows):
    """Where each domain stands, as the router hands it on: a row per
    (country, domain, user agent) — see blocks.by_ua."""
    return {(r["geo"], r["domain"], r["ua"]): r for r in by_ua(rows)}


def serp(engine, country, rows):
    return {"engine": engine, "device": "mobile", "country_code": country, "rows": rows}


def row(keyword, when, *hits):
    return {"keyword": keyword, "checked_at": when,
            "hits": [{"domain": d, "position": p} for d, p in hits]}


MON, TUE = datetime(2026, 10, 5, 7, 0), datetime(2026, 10, 6, 7, 0)

POSITIONS = {"serps": [
    serp("google", "kg", [
        row("zazino", MON, ("zazino.kg", 1), ("lucky-zazino.pro", 4)),
        row("zazino вход", TUE, ("zazino.kg", 3)),
        row("zazino бонус", TUE),                              # checked, none of ours on it
    ]),
    serp("yandex", "kg", [row("Zazino", TUE, ("zazino.kg", 2))]),
    serp("google", "kz", [row("zazino", MON, ("zazino.kg", 7))]),
    serp("google", "ru", [row("zazino", MON, ("zazino.kg", 1))]),
    serp("google", None, [row("zazino", MON, ("zazino.kg", 1))]),
]}


class TestInSerps:
    def by_key(self, geos=("KG", "KZ")):
        return {(r["geo"], r["domain"]): r for r in in_serps(POSITIONS, list(geos))}

    def test_one_row_per_country_and_domain(self):
        assert set(self.by_key()) == {("KG", "zazino.kg"), ("KG", "lucky-zazino.pro"), ("KZ", "zazino.kg")}

    def test_a_country_that_is_not_one_of_the_projects_is_left_out(self):
        assert not any(geo == "RU" for geo, _ in self.by_key())
        assert ("RU", "zazino.kg") in self.by_key(geos=("KG", "KZ", "RU"))

    def test_a_serp_without_a_country_has_no_geo(self):
        assert all(geo for geo, _ in self.by_key(geos=("KG", "KZ", "RU", "")))

    def test_keywords_are_counted_once_whatever_the_engine_or_the_case(self):
        kg = self.by_key()[("KG", "zazino.kg")]
        # "zazino" on Google and "Zazino" on Yandex are one keyword; "zazino вход" is another.
        assert kg["keywords"] == 2
        assert kg["engines"] == ["google", "yandex"]

    def test_the_best_position_and_where_it_was(self):
        kg = self.by_key()[("KG", "zazino.kg")]
        assert (kg["best_position"], kg["best_keyword"], kg["best_engine"]) == (1, "zazino", "google")
        assert self.by_key()[("KZ", "zazino.kg")]["best_position"] == 7

    def test_last_seen_is_the_newest_page_it_was_on(self):
        assert self.by_key()[("KG", "zazino.kg")]["last_seen"] == TUE
        assert self.by_key()[("KG", "lucky-zazino.pro")]["last_seen"] == MON

    def test_nothing_found_is_no_rows(self):
        assert in_serps({"serps": []}, ["KG"]) == []
        assert in_serps(POSITIONS, []) == []

    def test_the_same_standing_per_engine(self):
        # Google and Yandex are handled differently, so each says where the
        # domain stands in it: #1 for two keywords in Google, #2 in Yandex.
        kg = self.by_key()[("KG", "zazino.kg")]
        assert kg["by_engine"] == {
            "google": {"keywords": 2, "best_position": 1, "best_keyword": "zazino", "last_seen": TUE},
            "yandex": {"keywords": 1, "best_position": 2, "best_keyword": "Zazino", "last_seen": TUE},
        }
        assert list(self.by_key()[("KG", "lucky-zazino.pro")]["by_engine"]) == ["google"]


#: The Proxy Checker's answer, as the user gave it (2026-10-06).
ANSWER = {
    "example1.com": {"KG - Provider A": "PASS", "KG - Provider B": "PASS", "KG - Provider C": "PASS"},
    "example2.com": {"KG - Provider A": "PASS", "KG - Provider B": "PASS", "KG - Provider C": "PASS"},
}


class TestReadingAnAnswer:
    def test_the_users_example_a_status_per_proxy_per_domain(self):
        assert read_answer(ANSWER, ["example1.com", "example2.com"]) == ANSWER

    def test_proxy_names_and_statuses_are_kept_as_given(self):
        data = {"example1.com": {"KG - Provider A": "PASS", "KG - Provider B": "Some New Status "}}
        assert read_answer(data, ["example1.com"]) == {
            "example1.com": {"KG - Provider A": "PASS", "KG - Provider B": "Some New Status"}}

    def test_any_number_of_proxies(self):
        one = {"example1.com": {"KG - Provider B": "PASS"}}
        many = {"example1.com": {f"KG - Proxy {i}": "PASS" for i in range(12)}}
        assert read_answer(one, ["example1.com"]) == one
        assert len(read_answer(many, ["example1.com"])["example1.com"]) == 12

    def test_the_domain_is_matched_whatever_its_case(self):
        got = read_answer({"Example1.COM": {"KG - Provider B": "PASS"}}, ["example1.com"])
        assert got == {"example1.com": {"KG - Provider B": "PASS"}}

    def test_a_domain_that_was_not_asked_about_is_not_believed(self):
        assert read_answer(ANSWER, ["example1.com"]) == {"example1.com": ANSWER["example1.com"]}
        assert read_answer(ANSWER, ["zazino.kg"]) == {}

    def test_an_answer_of_another_shape_records_nothing(self):
        for data in (None, "ok", [], {"status": "ok"}, {"example1.com": "PASS"}, {"example1.com": {}},
                     {"example1.com": {"KG - Provider B": None}}, {"example1.com": {"KG - Provider B": {"x": 1}}}):
            assert read_answer(data, ["example1.com"]) == {}, data


class TestKinds:
    """Used to order and filter the rows — never shown as a label."""

    def test_all_pass_one_not_and_no_report(self):
        assert kind_of({"KG - Provider B": "PASS", "KG - Provider C": "pass "}) == PASS
        assert kind_of({"KG - Provider B": "PASS", "KG - Provider C": "FAIL"}) == NOT_PASS
        assert kind_of({"KG - Provider B": "anything else"}) == NOT_PASS
        assert kind_of(None) == UNCHECKED and kind_of({}) == UNCHECKED

    def test_trouble_first_most_proxies_failing_on_top_then_by_position(self):
        def r(domain, proxies, best):
            return {"geo": "KG", "domain": domain, "proxies": proxies, "kind": kind_of(proxies), "best_position": best}

        rows = [
            r("fine-1", {"a": "PASS", "b": "PASS"}, 1),
            r("one-down-9", {"a": "FAIL", "b": "PASS"}, 9),
            r("unchecked-2", None, 2),
            r("both-down-5", {"a": "FAIL", "b": "FAIL"}, 5),
            r("one-down-3", {"a": "PASS", "b": "FAIL"}, 3),
        ]
        assert [x["domain"] for x in ordered(rows)] == [
            "both-down-5", "one-down-3", "one-down-9", "unchecked-2", "fine-1"]
        assert counts(rows) == {"in_serps": 5, NOT_PASS: 3, PASS: 1, UNCHECKED: 1}

    def test_each_country_has_its_own_proxies_as_columns(self):
        rows = [
            {"geo": "KG", "proxies": {"KG - Provider B": "PASS", "KG - Provider A": "PASS"}},
            {"geo": "KG", "proxies": {"KG - Provider C": "PASS"}},
            {"geo": "KZ", "proxies": {"KZ - Provider A": "PASS"}},
            {"geo": "UZ", "proxies": None},
        ]
        assert proxies_by_geo(rows) == {
            "KG": ["KG - Provider A", "KG - Provider B", "KG - Provider C"], "KZ": ["KZ - Provider A"], "UZ": []}


class TestDemo:
    def test_demo_rows_have_the_answers_own_shape_and_are_the_same_on_every_visit(self):
        now = datetime(2026, 10, 6, 12, 0)
        first = [demo_statuses("KG", f"site-{i}.example", now) for i in range(300)]
        assert first == [demo_statuses("KG", f"site-{i}.example", now) for i in range(300)]
        kinds = {kind_of(p) for p, _ in first}
        assert kinds == {PASS, NOT_PASS, UNCHECKED}        # every kind of row shows up
        failing = set()
        for proxies, when in first:
            assert (when is None) == (proxies is None)
            if proxies:
                assert when < now
                assert list(proxies) == ["KG - Demo 1", "KG - Demo 2", "KG - Demo 3"]
                assert set(proxies.values()) <= {"PASS", DEMO_NOT_PASS}
                failing.add(sum(s != "PASS" for s in proxies.values()))
        # Rows with one proxy down and rows with all of them down both appear.
        assert {1, 3} <= failing


AMP = {"zazino.kg": ["amp-one.example"], "lucky-zazino.pro": ["amp-two.example", "amp-three.example"]}


class TestAmp:
    """The AMP domain of the day rides with its main domain (user, 2026-10-13:
    "the AMP domains will be sent to the Proxy Checker"; the Overview shows
    "one table for non-AMP and one for AMP")."""

    def test_each_countrys_found_domains_are_followed_by_their_amp_domains(self):
        found = {"KG": ["lucky-zazino.pro", "zazino.kg"], "KZ": ["zazino.kg"], "UZ": ["zazino.online"]}
        assert add_amp(found, AMP) == {
            "KG": ["lucky-zazino.pro", "zazino.kg", "amp-two.example", "amp-three.example", "amp-one.example"],
            "KZ": ["zazino.kg", "amp-one.example"],
            "UZ": ["zazino.online"],                 # no AMP domain: sent as before
        }

    def test_an_amp_domain_is_not_sent_for_a_country_its_main_domain_was_not_found_in(self):
        assert "amp-two.example" not in add_amp({"KZ": ["zazino.kg"]}, AMP)["KZ"]

    def test_a_project_without_a_rotator_sends_exactly_what_it_did(self):
        found = {"KG": ["zazino.kg"]}
        assert add_amp(found, {}) == found

    def test_nothing_is_sent_twice(self):
        # Two domains sharing one AMP domain, and an AMP domain that is itself a found domain.
        amp = {"a.example": ["shared.example"], "b.example": ["shared.example"], "c.example": ["a.example"]}
        assert add_amp({"KG": ["a.example", "b.example", "c.example"]}, amp) == {
            "KG": ["a.example", "b.example", "c.example", "shared.example"]}

    def test_an_amp_row_carries_its_main_domains_standing(self):
        rows = in_serps(POSITIONS, ["KG", "KZ"])
        got = {(r["geo"], r["domain"]): r for r in amp_rows(rows, AMP)}
        assert set(got) == {("KG", "amp-one.example"), ("KZ", "amp-one.example"),
                            ("KG", "amp-two.example"), ("KG", "amp-three.example")}
        kg = got[("KG", "amp-one.example")]
        assert kg["main_domain"] == "zazino.kg"
        assert (kg["best_position"], kg["keywords"], kg["last_seen"]) == (1, 2, TUE)
        assert got[("KZ", "amp-one.example")]["best_position"] == 7

    def test_no_amp_domains_no_amp_rows(self):
        assert amp_rows(in_serps(POSITIONS, ["KG"]), {}) == []


#: A site Google shows at #9 and Yandex at #1, and one only Yandex shows.
TWO_ENGINES = {"serps": [
    serp("google", "kz", [row("q", MON, ("site.kz", 9))]),
    serp("yandex", "kz", [row("q", TUE, ("site.kz", 1), ("yandex-only.kz", 2))]),
]}
TWO_AMP = {"site.kz": ["amp-site.example"], "yandex-only.kz": ["amp-yandex-only.example"]}


class TestNoAmpInYandex:
    """User, 2026-11-29: "We do not use AMP for Yandex. Yandex does not
    support it." A visitor from a Yandex SERP lands on the site itself."""

    STANDING = by_ua(in_serps(TWO_ENGINES, ["KZ"]))
    BY_KEY = keyed(STANDING)
    DOWN = {"KZ - Provider A": "FAIL"}

    def check(self, domain, main_domain=None, ua="google"):
        return {"geo": "KZ", "domain": domain, "main_domain": main_domain, "statuses": self.DOWN, "checked_at": TUE,
                "ua": ua}

    def test_a_site_only_yandex_shows_brings_no_amp_domain(self):
        assert [r["domain"] for r in amp_rows(self.STANDING, TWO_AMP)] == ["amp-site.example"]

    def test_the_amp_domain_stands_where_its_site_stands_in_google_not_in_yandex(self):
        (amp,) = amp_rows(self.STANDING, TWO_AMP)
        assert (amp["best_position"], amp["engines"], amp["best_engine"], amp["last_seen"]) == (9, ["google"], "google", MON)
        assert list(amp["by_engine"]) == ["google"]

    def test_the_blocks_tab_rides_only_with_what_google_shows(self):
        _main, amp = period_rows(self.STANDING, [], TWO_AMP)
        assert [(r["domain"], r["best_position"]) for r in amp] == [("amp-site.example", 9)]

    def test_a_checked_amp_domain_takes_its_sites_google_standing_or_none(self):
        checks = [self.check("amp-site.example", "site.kz"), self.check("amp-yandex-only.example", "yandex-only.kz")]
        for rows in (not_passing(checks, self.BY_KEY)[1], period_rows(self.STANDING, checks, {})[1]):
            got = {r["domain"]: r for r in rows}
            assert got["amp-site.example"]["best_position"] == 9
            # Its site is only in Yandex: listed, as it was checked, with no standing.
            assert (got["amp-yandex-only.example"]["best_position"], got["amp-yandex-only.example"]["engines"]) == (None, [])

    def test_the_site_stands_where_the_engine_of_its_user_agent_shows_it(self):
        main, _amp = not_passing([self.check("site.kz")], self.BY_KEY)
        assert (main[0]["best_position"], main[0]["engines"], main[0]["ua"]) == (9, ["google"], "google")
        main, _amp = not_passing([self.check("site.kz", ua="yandex")], self.BY_KEY)
        assert (main[0]["best_position"], main[0]["engines"], main[0]["ua"]) == (1, ["yandex"], "yandex")
        # Both engines' standing stays on the row, for the "also in" note.
        assert set(main[0]["by_engine"]) == {"google", "yandex"}

    def test_sending_brings_only_the_amp_domains_of_what_google_showed(self):
        found = {"KZ": ["site.kz", "yandex-only.kz"]}
        assert add_amp(found, TWO_AMP, carriers={"KZ": ["site.kz"]}) == {
            "KZ": ["site.kz", "yandex-only.kz", "amp-site.example"]}
        # A country Google showed nothing in sends no AMP domain at all.
        assert add_amp(found, TWO_AMP, carriers={}) == found


class TestNotPassingInAPeriod:
    """The Overview's list for a chosen day or period (user, 2026-10-13: "let
    the user select the date to see the domains that do not pass in Blocks").
    The period is about when the proxies answered."""

    STANDING = keyed(in_serps(POSITIONS, ["KG", "KZ"]))
    OK = {"KG - Provider A": "PASS", "KG - Provider B": "PASS"}
    DOWN = {"KG - Provider A": "PASS", "KG - Provider B": "FAIL"}

    def check(self, domain, statuses, main_domain=None, geo="KG", when=TUE):
        return {"geo": geo, "domain": domain, "main_domain": main_domain, "statuses": statuses, "checked_at": when}

    def test_only_the_checks_that_did_not_pass_are_listed(self):
        main, amp = not_passing([self.check("zazino.kg", self.DOWN), self.check("lucky-zazino.pro", self.OK)], self.STANDING)
        assert [(r["geo"], r["domain"]) for r in main] == [("KG", "zazino.kg")]
        assert main[0]["proxies"] == self.DOWN and main[0]["checked_at"] == TUE and main[0]["kind"] == NOT_PASS
        assert (main[0]["best_position"], main[0]["keywords"]) == (1, 2)     # and where it ranks
        assert amp == []

    def test_nothing_checked_in_the_period_is_nothing_listed(self):
        assert not_passing([], self.STANDING) == ([], [])

    def test_a_checked_domain_with_no_standing_on_record_is_still_listed(self):
        # It was sent because a SERP showed it; that the SERP is older than
        # the lookup window is no reason to hide a failing domain.
        main, _amp = not_passing([self.check("older.example", self.DOWN)], self.STANDING)
        assert [r["domain"] for r in main] == ["older.example"]
        assert main[0]["best_position"] is None and main[0]["engines"] == []
        assert main[0]["by_engine"] == {}

    def test_a_row_carries_its_standing_per_engine(self):
        main, _amp = not_passing([self.check("zazino.kg", self.DOWN)], self.STANDING)
        assert {e: s["best_position"] for e, s in main[0]["by_engine"].items()} == {"google": 1, "yandex": 2}

    def test_an_amp_domain_goes_to_the_amp_table_under_the_site_it_was_the_amp_domain_of(self):
        checks = [
            self.check("old-amp.example", self.DOWN, main_domain="zazino.kg", when=MON),
            self.check("fine-amp.example", self.OK, main_domain="lucky-zazino.pro", when=MON),
        ]
        main, amp = not_passing(checks, self.STANDING)
        assert main == []
        assert [(r["domain"], r["main_domain"]) for r in amp] == [("old-amp.example", "zazino.kg")]
        assert amp[0]["best_position"] == 1 and amp[0]["keywords"] == 2      # the site's standing
        assert amp[0]["checked_at"] == MON

    def test_the_worst_come_first(self):
        both = {"KG - Provider A": "FAIL", "KG - Provider B": "FAIL"}
        main, _amp = not_passing([self.check("zazino.kg", self.DOWN), self.check("lucky-zazino.pro", both)], self.STANDING)
        assert [r["domain"] for r in main] == ["lucky-zazino.pro", "zazino.kg"]


class TestTheBlocksTabForAPeriod:
    """The Blocks tab takes the same period as the Overview and the positions
    (user, 2026-10-13: "give the same time selection options for consistency").
    Every domain in the SERPs is a row; its statuses are the proxies' newest
    answer inside the period, or nothing."""

    STANDING = by_ua(in_serps(POSITIONS, ["KG", "KZ"]))
    OK = {"KG - Provider A": "PASS", "KG - Provider B": "PASS"}
    DOWN = {"KG - Provider A": "PASS", "KG - Provider B": "FAIL"}

    def check(self, domain, statuses, main_domain=None, geo="KG", when=TUE):
        return {"geo": geo, "domain": domain, "main_domain": main_domain, "statuses": statuses, "checked_at": when}

    def by_key(self, rows):
        """The rows of Google's user agent — the one the checks here were made with."""
        return {(r["geo"], r["domain"]): r for r in rows if r["ua"] == "google"}

    def test_a_check_with_one_user_agent_says_nothing_of_the_other(self):
        main, _amp = period_rows(self.STANDING, [self.check(self.STANDING[0]["domain"], self.DOWN)], {})
        # The domain Yandex shows too has a row of Yandex's user agent, unanswered.
        (yandex,) = [r for r in main if r["ua"] == "yandex"]
        assert (yandex["kind"], yandex["engines"], yandex["best_position"]) == (UNCHECKED, ["yandex"], 2)

    def test_every_domain_in_the_serps_is_a_row_checked_or_not(self):
        main, amp = period_rows(self.STANDING, [self.check("zazino.kg", self.DOWN)], {})
        got = self.by_key(main)
        assert set(got) == {("KG", "zazino.kg"), ("KG", "lucky-zazino.pro"), ("KZ", "zazino.kg")}
        assert got[("KG", "zazino.kg")]["proxies"] == self.DOWN and got[("KG", "zazino.kg")]["kind"] == NOT_PASS
        assert got[("KG", "zazino.kg")]["checked_at"] == TUE
        # Not answered about in the period: a row all the same, with nothing in it.
        unchecked = got[("KG", "lucky-zazino.pro")]
        assert unchecked["proxies"] is None and unchecked["checked_at"] is None and unchecked["kind"] == UNCHECKED
        # A check in one country says nothing about the same domain in another.
        assert got[("KZ", "zazino.kg")]["kind"] == UNCHECKED
        assert amp == []

    def test_trouble_first(self):
        main, _amp = period_rows(self.STANDING, [self.check("lucky-zazino.pro", self.DOWN)], {})
        assert (main[0]["geo"], main[0]["domain"]) == ("KG", "lucky-zazino.pro")

    def test_a_checked_domain_no_serp_on_record_shows_is_still_a_row(self):
        main, _amp = period_rows(self.STANDING, [self.check("older.example", self.OK)], {})
        row = self.by_key(main)[("KG", "older.example")]
        assert row["kind"] == PASS and row["best_position"] is None and row["engines"] == []

    def test_amp_domains_checked_in_the_period_are_rows_under_their_site(self):
        checks = [self.check("amp-then.example", self.DOWN, main_domain="zazino.kg", when=MON)]
        _main, amp = period_rows(self.STANDING, checks, {})
        assert [(r["geo"], r["domain"], r["main_domain"], r["kind"]) for r in amp] == [
            ("KG", "amp-then.example", "zazino.kg", NOT_PASS)]
        assert amp[0]["best_position"] == 1                 # where its site stands

    def test_a_period_that_reaches_today_adds_todays_amp_domains_still_unchecked(self):
        amp_now = {"zazino.kg": ["amp-today.example"]}
        _main, amp = period_rows(self.STANDING, [], amp_now)
        assert {(r["geo"], r["domain"], r["kind"]) for r in amp} == {
            ("KG", "amp-today.example", UNCHECKED), ("KZ", "amp-today.example", UNCHECKED)}

    def test_todays_amp_domain_already_checked_is_one_row_not_two(self):
        amp_now = {"zazino.kg": ["amp-today.example"]}
        checks = [self.check("amp-today.example", self.OK, main_domain="zazino.kg")]
        _main, amp = period_rows(self.STANDING, checks, amp_now)
        kg = [r for r in amp if r["geo"] == "KG"]
        assert len(kg) == 1 and kg[0]["kind"] == PASS

    def test_a_past_period_has_only_the_amp_domains_that_were_checked_in_it(self):
        # No mapping is given for a period that does not reach today.
        _main, amp = period_rows(self.STANDING, [], {})
        assert amp == []


#: SERPs that show AMP domains themselves, as the positions tables report
#: them: the hit is the AMP host, `amp_of` its site.
AMP_POSITIONS = {"serps": [
    serp("google", "kg", [
        {"keyword": "zazino", "checked_at": TUE, "hits": [
            {"domain": "amp-shown.example", "position": 2, "amp_of": "zazino.kg"},
            {"domain": "zazino.kg", "position": 5, "amp_of": None},
        ]},
        {"keyword": "zazino вход", "checked_at": TUE, "hits": [
            {"domain": "amp-alone.example", "position": 3, "amp_of": "lucky-zazino.pro"},
        ]},
    ]),
]}


class TestAmpDomainsInTheSerpsThemselves:
    """An AMP domain a SERP shows is listed in its own right, whether or not
    its main domain is on that page (user, 2026-10-13: "Yes, send them and
    show in Blocks")."""

    STANDING = by_ua(in_serps(AMP_POSITIONS, ["KG"]))
    DOWN = {"KG - Provider A": "PASS", "KG - Provider B": "FAIL"}

    def check(self, domain, statuses, main_domain=None):
        return {"geo": "KG", "domain": domain, "main_domain": main_domain, "statuses": statuses, "checked_at": TUE}

    def test_it_is_in_the_serps_under_its_own_name_and_names_its_site(self):
        got = {r["domain"]: r for r in self.STANDING}
        assert set(got) == {"zazino.kg", "amp-shown.example", "amp-alone.example"}
        assert (got["amp-shown.example"]["main_domain"], got["amp-shown.example"]["best_position"]) == ("zazino.kg", 2)
        assert got["amp-alone.example"]["main_domain"] == "lucky-zazino.pro"
        assert "main_domain" not in got["zazino.kg"] and got["zazino.kg"]["best_position"] == 5

    def test_it_is_a_row_of_the_amp_table_with_its_own_standing_checked_or_not(self):
        main, amp = period_rows(self.STANDING, [self.check("amp-shown.example", self.DOWN, "zazino.kg")], {})
        assert [r["domain"] for r in main] == ["zazino.kg"]
        got = {r["domain"]: r for r in amp}
        assert set(got) == {"amp-shown.example", "amp-alone.example"}
        shown, alone = got["amp-shown.example"], got["amp-alone.example"]
        assert (shown["kind"], shown["own_standing"], shown["best_position"]) == (NOT_PASS, True, 2)
        # Its main domain is on no page, and no proxy has answered: a row all the same.
        assert (alone["kind"], alone["own_standing"], alone["best_position"], alone["main_domain"]) == (
            UNCHECKED, True, 3, "lucky-zazino.pro")

    def test_an_amp_domain_that_only_rides_along_carries_its_sites_standing_and_says_so(self):
        amp_now = {"zazino.kg": ["amp-today.example", "amp-shown.example"]}
        _main, amp = period_rows(self.STANDING, [], amp_now)
        got = {r["domain"]: r for r in amp}
        assert (got["amp-today.example"]["own_standing"], got["amp-today.example"]["best_position"]) == (False, 5)
        # Today's AMP domain that a SERP also shows is one row, with its own standing.
        assert len(amp) == 3 and (got["amp-shown.example"]["own_standing"], got["amp-shown.example"]["best_position"]) == (True, 2)

    def test_an_amp_domain_checked_in_a_period_no_serp_shows_it_in_stands_with_its_site(self):
        _main, amp = period_rows(self.STANDING, [self.check("amp-old.example", self.DOWN, "zazino.kg")], {})
        old = {r["domain"]: r for r in amp}["amp-old.example"]
        assert (old["own_standing"], old["best_position"], old["main_domain"]) == (False, 5, "zazino.kg")

    def test_what_did_not_pass_takes_the_amp_domains_own_standing_when_it_has_one(self):
        by_key = keyed(self.STANDING)
        checks = [self.check("amp-shown.example", self.DOWN, "zazino.kg"),
                  self.check("amp-old.example", self.DOWN, "zazino.kg"),
                  self.check("zazino.kg", self.DOWN)]
        main, amp = not_passing(checks, by_key)
        assert [(r["domain"], r["best_position"]) for r in main] == [("zazino.kg", 5)]
        assert "own_standing" not in main[0]
        got = {r["domain"]: r for r in amp}
        assert (got["amp-shown.example"]["own_standing"], got["amp-shown.example"]["best_position"]) == (True, 2)
        assert (got["amp-old.example"]["own_standing"], got["amp-old.example"]["best_position"]) == (False, 5)


class TestOverviewListHasTodaysAmpDomainsOnly:
    """User, 2026-11-29: "in Обзор … show only the today's AMPs"."""

    STANDING = keyed(in_serps(AMP_POSITIONS, ["KG"]))
    DOWN = {"KG - Provider A": "FAIL"}

    def check(self, domain, main_domain=None):
        return {"geo": "KG", "domain": domain, "main_domain": main_domain, "statuses": self.DOWN, "checked_at": TUE}

    def test_an_earlier_amp_domain_is_left_out_of_the_rows_and_the_counts(self):
        checks = [self.check("zazino.kg"), self.check("amp-today.example", "zazino.kg"),
                  self.check("amp-yesterday.example", "zazino.kg")]
        got = overview_list(checks, self.STANDING, {"amp-today.example"})
        assert [r["domain"] for r in got["rows"]] == ["zazino.kg"]
        assert [r["domain"] for r in got["amp_rows"]] == ["amp-today.example"]
        assert (got["checked"], got["amp_checked"]) == (1, 1)

    def test_unchecked_counts_todays_amp_domains_in_the_serps_and_no_earlier_one(self):
        # The SERPs show zazino.kg, amp-shown.example and amp-alone.example; none checked.
        assert overview_list([], self.STANDING, set())["unchecked"] == 1
        assert overview_list([], self.STANDING, {"amp-shown.example"})["unchecked"] == 2

    def test_no_amp_domains_today_no_amp_rows(self):
        got = overview_list([self.check("amp-shown.example", "zazino.kg")], self.STANDING, set())
        assert got["amp_rows"] == [] and got["amp_checked"] == 0

    def test_how_many_earlier_ones_did_not_pass_is_said(self):
        checks = [self.check("amp-today.example", "site-one.example"), self.check("amp-yesterday.example", "site-one.example"),
                  {**self.check("amp-older.example", "site-one.example"), "statuses": {"KG - Provider A": "PASS"}}]
        assert overview_list(checks, self.STANDING, {"amp-today.example"})["amp_earlier"] == 1


class TestWhatAnEnginesEmptyListMeans:
    """User, 2026-12-13: no blocked domain in Google read as if Google's SERPs
    had never been loaded."""

    DOWN = {"KZ - Provider A": "FAIL"}
    OK = {"KZ - Provider A": "PASS"}

    def engines(self, positions, checks=(), geos=("KZ",)):
        standing = keyed(in_serps(positions, list(geos)))
        return overview_list(list(checks), standing, set(), engines_read(positions, list(geos)))["engines"]

    def serp(self, engine, hits, geo="kz"):
        return {"engine": engine, "country_code": geo, "rows": [{"keyword": "casino", "checked_at": MON, "hits": hits}]}

    def test_no_serp_was_loaded(self):
        got = self.engines({"serps": []})
        assert got == {e: {"read": False, "in_serps": 0, "checked": 0} for e in ("google", "yandex")}

    def test_loaded_and_none_of_ours_in_it(self):
        got = self.engines({"serps": [self.serp("google", [])]})
        assert got["google"] == {"read": True, "in_serps": 0, "checked": 0} and not got["yandex"]["read"]

    def test_ours_in_it_checked_or_not(self):
        hits = [{"domain": "one.example", "position": 1}, {"domain": "two.example", "position": 2},
                {"domain": "amp.example", "position": 3, "amp_of": "one.example"}]
        check = {"geo": "KZ", "domain": "one.example", "main_domain": None, "statuses": self.OK, "checked_at": TUE}
        assert self.engines({"serps": [self.serp("google", hits)]}, [check])["google"] == {
            "read": True, "in_serps": 2, "checked": 1}

    def test_a_country_the_project_does_not_work_in_is_not_a_loaded_serp(self):
        assert not self.engines({"serps": [self.serp("google", [], geo="de")]})["google"]["read"]
