from datetime import date, timedelta

import pytest
from sqlalchemy import func, inspect, select, text

import config
from database import models as m
from database.connection import get_engine, session_scope
from database.schema import init_db
from modules import issue_manager as im
from modules import quality_engine as qe
from modules import reconciliation as rc


def new(s, **kw):
    base = dict(category="Duplicate TAG", description="TAG P-101 appears twice", severity="High", created_by="steward")
    return im.create_issue(s, **{**base, **kw})


def hist(engine, issue_id):
    return im.history_frame(engine, issue_id)


def walk_to_pending(s, issue_id):
    im.transition(s, issue_id, "Under Review", "lead")
    im.transition(s, issue_id, "Assigned", "lead", responsible_party="Eng. Ali")
    im.transition(s, issue_id, "In Progress", "Eng. Ali")
    im.transition(s, issue_id, "Pending Verification", "Eng. Ali", proposed_correction="Rename P-101 to P-102")


# ------------------------------------------------------------------ creation
def test_create_sets_defaults_codes_history_and_audit(engine):
    with session_scope(engine) as s:
        a, made = new(s, related_tag="P-101")
        b, _ = new(s, severity="Critical", description="second")
        c, _ = new(s, severity="Low", description="third")
        assert made and (a.issue_code, b.issue_code) == ("DQI-0001", "DQI-0002")
        assert (a.status, a.priority, b.priority, c.priority) == ("Open", "P2", "P1", "P4")
        assert a.target_date == date.today() + timedelta(days=config.SLA_DAYS["P2"]) and a.date_identified == date.today()
        assert s.scalar(select(func.count()).select_from(m.AuditLog).where(m.AuditLog.action == "issue_created")) == 3
    h = hist(engine, 1)
    assert list(h["action"]) == ["created"] and h.iloc[0]["new_status"] == "Open" and h.iloc[0]["changed_by"] == "steward"


@pytest.mark.parametrize("kw", [dict(severity="Huge"), dict(priority="P9"), dict(description="  "), dict(category="")])
def test_create_validates_input(engine, kw):
    with pytest.raises(ValueError):
        with session_scope(engine) as s:
            new(s, **kw)
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(m.DataQualityIssue)) == 0


def test_same_source_does_not_create_a_second_open_issue_but_may_recur_after_closing(engine):
    with session_scope(engine) as s:
        a, made1 = new(s, source_key="VAL|TAG-002|equipment|5", source_type="Validation")
        b, made2 = new(s, source_key="VAL|TAG-002|equipment|5", source_type="Validation")
        assert made1 and not made2 and a.id == b.id
        walk_to_pending(s, a.id)
        im.transition(s, a.id, "Closed", "Eng. Sara", approved_correction="Renamed", evidence="P&ID rev C", reviewed_by="Eng. Sara")
        c, made3 = new(s, source_key="VAL|TAG-002|equipment|5", source_type="Validation")
        assert made3 and c.id != a.id                      # the problem came back after closure -> a new issue, the old one stays in history


# ------------------------------------------------------------------ workflow
def test_full_workflow_with_history_and_required_fields(engine):
    with session_scope(engine) as s:
        i, _ = new(s)
        iid = i.id
        with pytest.raises(ValueError, match="responsible party"):
            im.transition(s, iid, "Assigned", "lead")
    with session_scope(engine) as s:
        walk_to_pending(s, iid)
        with pytest.raises(ValueError, match="approved correction, evidence, reviewed by"):
            im.transition(s, iid, "Closed", "Eng. Sara")
    with session_scope(engine) as s:
        with pytest.raises(ValueError, match="different person"):
            im.transition(s, iid, "Closed", "Eng. Ali", approved_correction="x", evidence="y", reviewed_by="eng. ali")
    with session_scope(engine) as s:
        issue = im.transition(s, iid, "Closed", "Eng. Sara", comment="verified on site", approved_correction="Renamed to P-102", evidence="P&ID rev C", reviewed_by="Eng. Sara")
        assert issue.status == "Closed" and issue.closure_date == date.today()
    h = hist(engine, iid)
    sc = h[h.action == "status_change"]
    assert list(zip(sc.old_status, sc.new_status)) == [("Open", "Under Review"), ("Under Review", "Assigned"), ("Assigned", "In Progress"), ("In Progress", "Pending Verification"),
                                                       ("Pending Verification", "Closed")]
    assert {"update:responsible_party", "update:proposed_correction", "update:approved_correction", "update:evidence", "update:reviewed_by"} <= set(h.action)
    assert h.iloc[-1]["changed_by"] == "Eng. Sara" and h.changed_at.notna().all()


def test_a_refused_step_changes_nothing_even_if_the_caller_swallows_the_error(engine):
    with session_scope(engine) as s:
        iid = new(s)[0].id
        walk_to_pending(s, iid)
    with session_scope(engine) as s:      # the error is caught INSIDE the transaction, so it will be committed afterwards
        with pytest.raises(ValueError, match="different person"):
            im.transition(s, iid, "Closed", "Eng. Ali", approved_correction="x", evidence="y", reviewed_by="Eng. Ali")
        with pytest.raises(ValueError, match="approved correction"):
            im.transition(s, iid, "Closed", "Eng. Sara", evidence="only evidence", reviewed_by="Eng. Sara")
        with pytest.raises(ValueError, match="cannot be edited"):
            im.transition(s, iid, "In Progress", "Eng. Ali", status="Closed")
        with pytest.raises(ValueError, match="Severity"):
            im.transition(s, iid, "In Progress", "Eng. Ali", severity="Enormous")
    with session_scope(engine) as s:
        i = s.get(m.DataQualityIssue, iid)
        assert i.status == "Pending Verification" and (i.approved_correction, i.evidence, i.reviewed_by, i.closure_date) == (None, None, None, None)
    h = hist(engine, iid)
    assert not (h.action.isin(["update:evidence", "update:reviewed_by", "update:approved_correction"])).any() and h.iloc[-1]["new_status"] == "Pending Verification"


def test_failed_multi_step_transaction_is_rolled_back_completely(engine):
    with session_scope(engine) as s:
        iid = new(s)[0].id
    with pytest.raises(ValueError):
        with session_scope(engine) as s:
            im.transition(s, iid, "Under Review", "lead")
            im.transition(s, iid, "Assigned", "lead", responsible_party="Eng. Ali")
            im.transition(s, iid, "In Progress", "Eng. Ali")
            im.transition(s, iid, "Pending Verification", "Eng. Ali")        # no proposed correction -> error -> everything above is undone
    with session_scope(engine) as s:
        assert s.get(m.DataQualityIssue, iid).status == "Open" and s.get(m.DataQualityIssue, iid).responsible_party is None
    assert list(hist(engine, iid)["action"]) == ["created"]


@pytest.mark.parametrize("src,dst", [("Open", "Closed"), ("Open", "In Progress"), ("Assigned", "Closed"), ("In Progress", "Closed"), ("Under Review", "Pending Verification")])
def test_invalid_transitions_are_refused(engine, src, dst):
    assert dst not in im.allowed_transitions(src)
    with session_scope(engine) as s:
        i, _ = new(s, responsible_party="Eng. Ali", proposed_correction="x")
        i.status = src
        with pytest.raises(ValueError, match="cannot move"):
            im.transition(s, i.id, dst, "lead")
        with pytest.raises(ValueError, match="Unknown status"):
            im.transition(s, i.id, "Done", "lead")


def test_reject_and_reopen_need_a_reason_and_keep_history(engine):
    with session_scope(engine) as s:
        iid = new(s)[0].id
        with pytest.raises(ValueError, match="reason for rejecting"):
            im.transition(s, iid, "Rejected", "lead")
    with session_scope(engine) as s:
        im.transition(s, iid, "Rejected", "lead", comment="Not a real duplicate: two different pumps")
        with pytest.raises(ValueError, match="re-open it"):
            im.update_issue(s, iid, {"description": "edit"}, "lead")
        with pytest.raises(ValueError, match="reason for re-opening"):
            im.transition(s, iid, "Open", "lead")
    with session_scope(engine) as s:
        issue = im.transition(s, iid, "Open", "lead", comment="Customer disagrees")
        assert issue.status == "Open" and issue.closure_date is None
    assert list(hist(engine, iid)["new_status"].dropna()) == ["Open", "Rejected", "Open"]


def test_closed_issue_can_be_reopened_and_closure_date_cleared(engine):
    with session_scope(engine) as s:
        iid = new(s)[0].id
        walk_to_pending(s, iid)
        im.transition(s, iid, "Closed", "Eng. Sara", approved_correction="a", evidence="b", reviewed_by="Eng. Sara")
        issue = im.transition(s, iid, "Open", "lead", comment="Recurred on site")
        assert issue.closure_date is None and issue.approved_correction == "a"      # earlier correction stays on record


# ------------------------------------------------------------------ editing and comments
def test_update_records_old_and_new_values_and_ignores_noops(engine):
    with session_scope(engine) as s:
        iid = new(s)[0].id
        assert im.update_issue(s, iid, {"severity": "Critical", "responsible_party": "Eng. Ali", "evidence": "  "}, "lead") == ["severity", "responsible_party"]
        assert im.update_issue(s, iid, {"severity": "Critical"}, "lead") == []
        with pytest.raises(ValueError):
            im.update_issue(s, iid, {"status": "Closed"}, "lead")           # status only changes through transition()
        with pytest.raises(ValueError):
            im.update_issue(s, iid, {"severity": "Enormous"}, "lead")
    h = hist(engine, iid)
    row = h[h.action == "update:severity"].iloc[0]
    assert (row.old_value, row.new_value, row.changed_by) == ("High", "Critical", "lead") and len(h[h.action.str.startswith("update:")]) == 2


def test_comments_work_on_closed_issues(engine):
    with session_scope(engine) as s:
        iid = new(s)[0].id
        im.transition(s, iid, "Rejected", "lead", comment="duplicate of another")
        im.add_comment(s, iid, "reviewer", "Confirmed on site visit")
        with pytest.raises(ValueError):
            im.add_comment(s, iid, "reviewer", "  ")
    assert hist(engine, iid).iloc[-1]["comment"] == "Confirmed on site visit"


# ------------------------------------------------------------------ never deleted
def test_issues_and_history_can_never_be_deleted(engine):
    with session_scope(engine) as s:
        iid = new(s)[0].id
        walk_to_pending(s, iid)
        im.transition(s, iid, "Closed", "Eng. Sara", approved_correction="a", evidence="b", reviewed_by="Eng. Sara")
    with pytest.raises(ValueError, match="never deleted"):
        with session_scope(engine) as s:
            s.delete(s.get(m.DataQualityIssue, iid))
    with pytest.raises(ValueError, match="never deleted"):
        with session_scope(engine) as s:
            s.delete(s.scalars(select(m.IssueHistory).limit(1)).one())
    with session_scope(engine) as s:
        assert s.get(m.DataQualityIssue, iid).status == "Closed"
        assert s.scalar(select(func.count()).select_from(m.IssueHistory)) >= 6
    assert not [n for n in dir(im) if n.lower().startswith(("delete", "remove", "purge"))]     # no delete API exists at all


# ------------------------------------------------------------------ from validation findings / reconciliation exceptions
def test_issues_from_findings_with_location_dedupe_and_saved_run_link(seeded_engine):
    engine = seeded_engine
    qe.run_validation(engine, triggered_by="steward")
    res = qe.run_engine(qe.load_frames(engine))
    crit = res.findings[res.findings.severity == "High"].head(6)
    with session_scope(engine) as s:
        out = im.issues_from_findings(s, crit, res.records, "steward")
        assert out["created"] == 6 and out["already_open"] == 0
        again = im.issues_from_findings(s, crit, res.records, "steward")
        assert again["created"] == 0 and again["already_open"] == 6                 # re-running creates no duplicates
        rows = s.scalars(select(m.DataQualityIssue)).all()
        assert all(i.source_type == "Validation" and i.source_key.startswith("VAL|") and i.field_id and i.facility_id and i.priority == "P2" for i in rows)
        assert all(i.validation_result_id for i in rows)                              # linked to the saved validation result
        assert all(i.description.startswith("[") and i.proposed_correction for i in rows)
        only_crit = im.issues_from_findings(s, res.findings, res.records, "steward", severities=["Critical"])
        assert only_crit["created"] == 0                                              # none exist in the sample, filter honoured


def test_issues_from_exceptions_use_review_correction_and_link_review(seeded_engine):
    engine = seeded_engine
    exc = rc.reconcile(qe.load_frames(engine)).exceptions
    pick = exc[exc.exception_type == "Conflicting pressure rating"].head(2)
    with session_scope(engine) as s:
        rc.save_review(s, pick.iloc[0].to_dict(), "Custom correction", "Eng. A", approved_value="Design pressure 12 bar per datasheet rev B")
        out = im.issues_from_exceptions(s, pick, "steward")
        assert out["created"] == 2 and im.issues_from_exceptions(s, pick, "steward")["created"] == 0
        first = s.scalar(select(m.DataQualityIssue).where(m.DataQualityIssue.source_key == "REC|" + pick.iloc[0]["exception_key"]))
        second = s.scalar(select(m.DataQualityIssue).where(m.DataQualityIssue.source_key == "REC|" + pick.iloc[1]["exception_key"]))
        assert first.proposed_correction == "Design pressure 12 bar per datasheet rev B"      # the approved correction travels with the issue
        assert second.proposed_correction == pick.iloc[1]["recommended_action"]
        assert first.source_type == "Reconciliation" and first.category == "Conflicting pressure rating" and first.field_id and first.related_tag == pick.iloc[0]["tag"]
        assert s.scalar(select(m.ReconciliationReview.issue_id)) == first.id


# ------------------------------------------------------------------ statistics, upgrade
def test_statistics_overdue_closure_rate_and_age(engine):
    with session_scope(engine) as s:
        a = new(s, description="a", target_date=date.today() - timedelta(days=3))[0].id       # overdue
        b = new(s, description="b")[0].id
        c = new(s, description="c")[0].id
        new(s, description="d", severity="Low")
        walk_to_pending(s, b)
        im.transition(s, b, "Closed", "Eng. Sara", approved_correction="x", evidence="y", reviewed_by="Eng. Sara")
        im.transition(s, c, "Rejected", "lead", comment="not valid")
    df = im.issues_frame(engine)
    st = im.statistics(df)
    assert (st["total"], st["open"], st["closed"], st["rejected"], st["overdue"]) == (4, 2, 1, 1, 1)
    assert st["closure_rate"] == pytest.approx(100 * 1 / 3) and st["avg_days_to_close"] == 0
    assert bool(df[df.id == a].iloc[0]["overdue"]) and not bool(df[df.id == b].iloc[0]["overdue"])      # closed issues are never 'overdue'
    assert im.statistics(im.issues_frame(engine).iloc[0:0])["closure_rate"] is None


def test_phase3_database_is_upgraded_for_issues(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'p3.db'}")
    init_db(eng)
    with eng.begin() as c:     # recreate the Phase 3 shape of the issue table (no source/created columns)
        c.execute(text("DROP TABLE data_quality_issues"))
        c.execute(text("CREATE TABLE data_quality_issues (id INTEGER PRIMARY KEY, issue_code VARCHAR(20) NOT NULL UNIQUE, validation_result_id INTEGER, related_tag VARCHAR(60), "
                       "discipline VARCHAR(50), category VARCHAR(60) NOT NULL, description TEXT NOT NULL, severity VARCHAR(20) NOT NULL, priority VARCHAR(5) NOT NULL, "
                       "responsible_party VARCHAR(100), date_identified DATE NOT NULL, target_date DATE, status VARCHAR(30) NOT NULL, proposed_correction TEXT, "
                       "approved_correction TEXT, evidence TEXT, closure_date DATE, reviewed_by VARCHAR(100), field_id INTEGER, facility_id INTEGER, area_id INTEGER)"))
    init_db(eng)
    assert {"source_type", "source_key", "created_by", "created_at", "updated_at"} <= {c["name"] for c in inspect(eng).get_columns("data_quality_issues")}
    with session_scope(eng) as s:
        assert new(s, source_key="K1")[1]
    init_db(eng)   # idempotent
