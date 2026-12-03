"""Edit checks for clinical data capture: raise queries on a CSV export and keep a verifiable audit trail."""
import argparse
import csv
import hashlib
import json
import math
import operator
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

OPERATORS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
             "==": operator.eq, "!=": operator.ne}
GENESIS = "0" * 64


class StudyError(Exception):
    """The review cannot be trusted: wrong study definition, missing column, broken audit trail."""


def parse(value, kind):
    if kind == "number":
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(value)
        return number
    if kind == "date":
        return datetime.strptime(value, "%Y-%m-%d").date()
    return value


def check_field(value, spec, today):
    """Return (parsed value or None, failed check or None)."""
    if not value:
        return None, "required" if spec.get("required") else None
    try:
        parsed = parse(value, spec["type"])
    except ValueError:
        return None, "type"
    if "pattern" in spec and not re.fullmatch(spec["pattern"], value):
        return None, "pattern"
    if "values" in spec and value not in spec["values"]:
        return None, "values"
    if "min" in spec and parsed < spec["min"]:
        return parsed, "min"
    if "max" in spec and parsed > spec["max"]:
        return parsed, "max"
    if spec["type"] == "date" and parsed > today:
        return parsed, "future"
    return parsed, None


def validate_study(study, columns):
    fields = study["fields"]
    used = {*fields, *study["key"], *(rule[side] for rule in study.get("rules", []) for side in ("left", "right"))}
    for name in sorted(used):
        if name not in fields:
            raise StudyError(f"{name}: used in the study but not declared as a field")
        if name not in columns:
            raise StudyError(f"{name}: column missing from the data")
    for name, spec in fields.items():
        if spec.get("type") not in ("text", "number", "date"):
            raise StudyError(f"{name}: type must be text, number or date")
    for rule in study.get("rules", []):
        if rule["op"] not in OPERATORS:
            raise StudyError(f"{rule['id']}: unknown operator {rule['op']}")


def review(records, study, today):
    if not records:
        raise StudyError("no record to review")
    validate_study(study, records[0])
    queries, seen = [], set()
    for row, record in enumerate(records, start=2):  # row 1 is the header, as in a spreadsheet
        def query(field, check, message, row=row, record=record):
            queries.append({"row": row, **{k: record[k] for k in study["key"]}, "field": field,
                            "value": record[field], "check": check, "message": message})

        key = tuple(record[k] for k in study["key"])
        if key in seen:
            query(study["key"][0], "duplicate", "Same key already entered")
            continue
        seen.add(key)

        values = {}
        for name, spec in study["fields"].items():
            values[name], failed = check_field((record[name] or "").strip(), spec, today)
            if failed:
                query(name, failed, f"{name} fails the '{failed}' check")
        for rule in study.get("rules", []):
            left, right = values[rule["left"]], values[rule["right"]]
            if left is not None and right is not None and not OPERATORS[rule["op"]](left, right):
                query(rule["left"], rule["id"], rule["message"])
    return queries


def digest(previous, event):
    return hashlib.sha256((previous + json.dumps(event, sort_keys=True)).encode()).hexdigest()


def verify_audit(path):
    """Return the number of valid entries, or point at the first line that was altered."""
    previous, count = GENESIS, 0
    for count, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        try:
            entry = json.loads(line)
            valid = entry["previous"] == previous and entry["hash"] == digest(previous, entry["event"])
        except (ValueError, KeyError, TypeError):
            valid = False
        if not valid:
            raise StudyError(f"audit trail altered at line {count}")
        previous = entry["hash"]
    return count


def append_audit(path, event):
    path, previous = Path(path), GENESIS
    if path.exists() and verify_audit(path):
        previous = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["hash"]
    with path.open("a", encoding="utf-8", newline="\n") as log:
        log.write(json.dumps({"event": event, "previous": previous, "hash": digest(previous, event)}) + "\n")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    reviewing = commands.add_parser("review", help="write queries.csv and log the run in audit.jsonl")
    reviewing.add_argument("data", type=Path)
    reviewing.add_argument("--study", type=Path, required=True)
    reviewing.add_argument("--today", type=date.fromisoformat, default=None, help="replay a past review")
    commands.add_parser("verify", help="check the audit trail").add_argument("log", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "verify":
            print(f"{verify_audit(args.log)} entries, chain intact")
            return 0
        study = yaml.safe_load(args.study.read_text(encoding="utf-8"))
        with args.data.open(encoding="utf-8-sig", newline="") as f:
            records = list(csv.DictReader(f))
        queries = review(records, study, args.today or date.today())
        append_audit("audit.jsonl", {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                     "data_sha256": sha256(args.data), "study_sha256": sha256(args.study),
                                     "records": len(records), "queries": len(queries)})
        with open("queries.csv", "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, ["row", *study["key"], "field", "value", "check", "message"])
            writer.writeheader()
            writer.writerows(queries)
    except (StudyError, OSError, yaml.YAMLError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"{len(records)} records, {len(queries)} queries (queries.csv)")
    return 1 if queries else 0


if __name__ == "__main__":
    sys.exit(main())
