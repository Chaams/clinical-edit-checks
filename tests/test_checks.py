import csv
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

import checks
from checks import StudyError, review, verify_audit

ROOT = Path(__file__).parent.parent
STUDY = {
    "key": ["subject", "visit"],
    "fields": {
        "subject": {"type": "text", "required": True, "pattern": r"\d{3}-\d{3}"},
        "visit": {"type": "text", "required": True, "values": ["SCREENING", "WEEK4"]},
        "consent_date": {"type": "date"},
        "visit_date": {"type": "date", "required": True},
        "sbp": {"type": "number", "min": 60, "max": 250},
        "dbp": {"type": "number", "min": 30, "max": 150},
    },
    "rules": [
        {"id": "BP-ORDER", "left": "dbp", "op": "<", "right": "sbp", "message": "Diastolic must be below systolic"},
        {"id": "CONSENT", "left": "consent_date", "op": "<=", "right": "visit_date", "message": "Visit before consent"},
    ],
}
GOOD = {"subject": "001-001", "visit": "SCREENING", "consent_date": "2026-01-05", "visit_date": "2026-01-05",
        "sbp": "120", "dbp": "80"}


def found(**changes):
    return [(q["field"], q["check"]) for q in review([{**GOOD, **changes}], STUDY, date(2026, 6, 1))]


def test_clean_record_raises_no_query():
    assert found() == []


@pytest.mark.parametrize("field,value,check", [
    ("visit_date", "", "required"),
    ("subject", "1-1", "pattern"),
    ("subject", "001-001x", "pattern"),
    ("visit", "WEEK5", "values"),
    ("sbp", "12O", "type"),           # letter O instead of zero
    ("sbp", "nan", "type"),           # float("nan") would pass every range check
    ("sbp", "251", "max"),
    ("sbp", "59.9", "min"),
    ("visit_date", "05/01/2026", "type"),
    ("visit_date", "2026-02-30", "type"),
    ("visit_date", "2026-06-02", "future"),
])
def test_field_checks(field, value, check):
    assert (field, check) in found(**{field: value})


@pytest.mark.parametrize("value", ["60", "250"])
def test_limits_are_included(value):
    assert ("sbp", "max") not in found(sbp=value, dbp="30") and ("sbp", "min") not in found(sbp=value, dbp="30")


def test_cross_field_rules():
    assert found(sbp="80", dbp="80") == [("dbp", "BP-ORDER")]
    assert found(consent_date="2026-01-06") == [("consent_date", "CONSENT")]


def test_rule_is_not_evaluated_on_missing_or_invalid_values():
    assert found(dbp="") == []
    assert found(sbp="12O") == [("sbp", "type")]


def test_duplicate_visit_is_reported_once_on_the_second_row():
    queries = review([GOOD, GOOD], STUDY, date(2026, 6, 1))
    assert [(q["row"], q["check"]) for q in queries] == [(3, "duplicate")]


def test_missing_column_stops_the_review():
    record = {k: v for k, v in GOOD.items() if k != "sbp"}
    with pytest.raises(StudyError, match="sbp"):
        review([record], STUDY, date(2026, 6, 1))


def test_rule_on_unknown_field_stops_the_review():
    study = {**STUDY, "rules": [{"id": "X", "left": "sbpp", "op": "<", "right": "sbp", "message": ""}]}
    with pytest.raises(StudyError, match="sbpp"):
        review([GOOD], study, date(2026, 6, 1))


def entries(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_audit_trail_detects_edits_and_deletions(tmp_path):
    log = tmp_path / "audit.jsonl"
    for number in range(3):
        checks.append_audit(log, {"run": number})
    assert verify_audit(log) == 3

    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text("\n".join([lines[0], lines[1].replace('"run": 1', '"run": 9'), lines[2]]), encoding="utf-8")
    with pytest.raises(StudyError, match="line 2"):
        verify_audit(log)
    log.write_text("\n".join([lines[0], lines[2]]), encoding="utf-8")
    with pytest.raises(StudyError, match="line 2"):
        verify_audit(log)


def run_cli(*args, cwd):
    return subprocess.run([sys.executable, str(ROOT / "checks.py"), *map(str, args)], cwd=cwd,
                          check=False, capture_output=True, text=True, encoding="utf-8")


def test_cli_finds_exactly_the_planted_errors(tmp_path):
    done = run_cli("review", ROOT / "examples/vitals.csv", "--study", ROOT / "examples/study.yaml",
                   "--today", "2026-06-01", cwd=tmp_path)
    assert done.returncode == 1, done.stderr
    with open(tmp_path / "queries.csv", encoding="utf-8", newline="") as f:
        raised = {(int(q["row"]), q["field"], q["check"]) for q in csv.DictReader(f)}
    with open(ROOT / "examples/planted_errors.csv", encoding="utf-8", newline="") as f:
        planted = {(int(q["row"]), q["field"], q["check"]) for q in csv.DictReader(f)}
    assert raised == planted
    assert entries(tmp_path / "audit.jsonl")[0]["event"]["queries"] == len(planted)
    assert run_cli("verify", "audit.jsonl", cwd=tmp_path).returncode == 0


def test_cli_bad_study_has_its_own_exit_code(tmp_path):
    assert run_cli("review", "absent.csv", "--study", "absent.yaml", cwd=tmp_path).returncode == 2
