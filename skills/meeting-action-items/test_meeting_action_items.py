#!/usr/bin/env python3
"""Tests for meeting_action_items.py. Run: python3 test_meeting_action_items.py"""
import json, os, subprocess, sys, tempfile
from pathlib import Path

# Subprocesses inherit this, so no test ever reads the real state dir.
_STATE_DIR = tempfile.mkdtemp(prefix="lyt-test-state-")
os.environ["LYT_STATE_DIR"] = _STATE_DIR

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import meeting_action_items as mai


def test_normalize():
    # bullet marker + checkbox + bold prefix + bare prefix strip sequentially
    assert mai.normalize("- [ ] **Ian:** Action: do the thing") == "do the thing"
    assert mai.normalize("  * **Team / Kareem:** Discuss sprint planning.") == "discuss sprint planning."
    assert mai.normalize("- [x] Send the survey  today") == "send the survey today"
    assert mai.normalize("- Plain bullet with no prefix") == "plain bullet with no prefix"


def test_key_for():
    k = mai.key_for("2026-05-11-platform-standup", mai.normalize(
        "- [ ] **Ian:** Write up the remaining IDP plan"))
    assert k.startswith("2026-05-11-platform-standup::")
    assert len(k.split("::")[1]) == 12


def test_extract_assignee():
    assert mai.extract_assignee("- [ ] **Ian:** do x") == "Ian"
    assert mai.extract_assignee("- [ ] **Team / Peter+Rafael:** scope it") == "Team / Peter+Rafael"
    assert mai.extract_assignee("- [ ] Matt: send survey") == "Matt"
    assert mai.extract_assignee("- [ ] no prefix here") == ""


def test_should_include_assignee():
    assert mai.should_include_assignee("") is True            # no prefix: everyone's
    assert mai.should_include_assignee("Ian") is True
    assert mai.should_include_assignee("Team / Peter+Rafael") is True   # any part matches
    assert mai.should_include_assignee("Ian/Matt") is True
    assert mai.should_include_assignee("Matt") is False
    assert mai.should_include_assignee("Equity Comp team") is False     # exact match only
    assert mai.should_include_assignee("Rashief") is False


def test_suggest_due():
    assert mai.suggest_due_from_text("ship by 2026-06-01 latest") == "2026-06-01"
    assert mai.suggest_due_from_text("get it done by EOW") == "Friday"
    assert mai.suggest_due_from_text("close out by end of month") == "end of month"
    assert mai.suggest_due_from_text("send today") == "today"
    assert mai.suggest_due_from_text("circle back tomorrow") == "tomorrow"
    assert mai.suggest_due_from_text("revisit next week") == "next week"
    assert mai.suggest_due_from_text("demo on friday") == "friday"
    assert mai.suggest_due_from_text("in 3 days please") == "in 3 days"
    assert mai.suggest_due_from_text("due June 1") == "jun 1"
    assert mai.suggest_due_from_text("deliver by 3/4") == "3/4"
    assert mai.suggest_due_from_text("completed 3/4 of the backlog") == ""   # fraction guard
    assert mai.suggest_due_from_text("nothing datelike here") == ""


def test_suggest_title():
    short = mai.suggest_title("Do the thing")
    assert short == "Do the thing"
    long = mai.suggest_title("Write up the remaining IDP plan three of four epics as a one-pager Confluence page so the team can continue")
    assert len(long) <= 71  # 70 + ellipsis char
    assert long.endswith("…")


def test_extract_action_items():
    md = """# Summary

## 1. Action Items

- [ ] **Ian:** First item
- [ ] **Matt:** Second item

## Next Section

- not an action item
"""
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
        f.write(md)
    bullets = mai.extract_action_items(Path(f.name))
    assert len(bullets) == 2
    assert "First item" in bullets[0]


def test_list_end_to_end():
    fixture_vault = HERE / "test-fixtures" / "vault"
    out = subprocess.run(
        [sys.executable, str(HERE / "meeting_action_items.py"),
         "--vault", str(fixture_vault), "list", "--since", "2026-06-01"],
        capture_output=True, text=True, check=True)
    data = json.loads(out.stdout)
    raws = [p["raw"] for p in data["pending"]]
    # included: Ian, joint Team/, no-prefix
    assert any("quarterly report" in r for r in raws)
    assert any("ARM runner" in r for r in raws)
    assert any("no assignee prefix" in r for r in raws)
    # excluded: Matt, Equity Comp team (exact-match rule)
    assert not any("survey" in r for r in raws)
    assert not any("grants" in r for r in raws)
    assert data["filtered_count"] == 2
    # checked bullet auto-reported, not pending
    assert len(data["auto_checked"]) == 1
    assert "offsite room" in data["auto_checked"][0]["raw"]
    # state-deduped item absent
    assert not any("Already-handled" in r for r in raws)
    # suggestions: due inferred from "by Friday"
    rpt = next(p for p in data["pending"] if "quarterly report" in p["raw"])
    assert rpt["suggested"]["due"].lower() == "friday"
    assert rpt["suggested"]["priority"] == "p2"
    assert "From meeting: standup (2026-06-01)" in rpt["suggested"]["description"]


def test_list_is_pure():
    fixture_vault = HERE / "test-fixtures" / "vault"
    state_path = fixture_vault / ".lyt-assistant" / "_action-item-state.json"
    before = state_path.read_text()
    subprocess.run(
        [sys.executable, str(HERE / "meeting_action_items.py"),
         "--vault", str(fixture_vault), "list", "--since", "2026-06-01"],
        capture_output=True, text=True, check=True)
    assert state_path.read_text() == before, "list must never write state"


def test_apply_dry_run():
    import shutil
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        listing = json.loads(subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "list", "--since", "2026-06-01"],
            capture_output=True, text=True, check=True).stdout)
        item = next(p for p in listing["pending"]
                    if "quarterly report" in p["raw"])
        payload = {
            "auto_checked": listing["auto_checked"],
            "decisions": [
                {"key": item["key"], "meeting_dir": item["meeting_dir"],
                 "raw": item["raw"], "action": "todo",
                 "title": item["suggested"]["title"],
                 "description": item["suggested"]["description"],
                 "due": item["suggested"]["due"],
                 "priority": item["suggested"]["priority"]},
                {"key": "k2", "meeting_dir": "2026-06-01-standup",
                 "raw": "- [ ] x", "action": "dismiss"},
                {"key": "k3", "meeting_dir": "2026-06-01-standup",
                 "raw": "- [ ] y", "action": "skip"},
            ],
        }
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply", "--dry-run"],
            input=json.dumps(payload), capture_output=True, text=True,
            check=True)
        results = {r["key"]: r["outcome"]
                   for r in json.loads(out.stdout)["results"]}
        assert results[item["key"]] == "created"
        assert results["k2"] == "dismissed"
        assert results["k3"] == "skipped"
        state = json.loads(
            (vault / ".lyt-assistant" / "_action-item-state.json").read_text())
        assert state["items"][item["key"]]["status"] == "todoed"
        assert state["items"]["k2"]["status"] == "dismissed"
        assert "k3" not in state["items"]          # skip writes nothing
        assert state["items"][listing["auto_checked"][0]["key"]]["status"] == "todoed"
        assert state["last_run"] is not None


def test_apply_failing_td():
    import os, shutil, stat
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        fakedir = Path(td_dir) / "fakebin"
        fakedir.mkdir()
        fake_td = fakedir / "td"
        fake_td.write_text(
            '#!/bin/sh\nif [ "$1" = "auth" ]; then exit 0; fi\n'
            'echo "boom" >&2\nexit 1\n')
        fake_td.chmod(fake_td.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP
                      | stat.S_IXOTH)
        env = {**os.environ, "PATH": f"{fakedir}:{os.environ['PATH']}"}
        listing = json.loads(subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "list", "--since", "2026-06-01"],
            capture_output=True, text=True, check=True).stdout)
        item = next(p for p in listing["pending"]
                    if "quarterly report" in p["raw"])
        payload = {
            "auto_checked": [],
            "decisions": [
                {"key": item["key"], "meeting_dir": item["meeting_dir"],
                 "raw": item["raw"], "action": "todo",
                 "title": item["suggested"]["title"],
                 "description": item["suggested"]["description"],
                 "due": item["suggested"]["due"],
                 "priority": item["suggested"]["priority"]},
            ],
        }
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply"],
            input=json.dumps(payload), capture_output=True, text=True,
            env=env)
        assert out.returncode == 1, out.stderr
        results = json.loads(out.stdout)["results"]
        assert len(results) == 1
        assert results[0]["outcome"] == "failed"
        assert "boom" in results[0]["error"]
        state = json.loads(
            (vault / ".lyt-assistant" / "_action-item-state.json").read_text())
        assert item["key"] not in state["items"]   # failed item not recorded
        assert state["last_run"] != "2026-06-02T18:00:00-07:00"


def test_apply_dedup_malformed_td_json():
    import os, shutil, stat
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        fakedir = Path(td_dir) / "fakebin"
        fakedir.mkdir()
        fake_td = fakedir / "td"
        fake_td.write_text(
            '#!/bin/sh\n'
            'if [ "$1" = "auth" ]; then exit 0; fi\n'
            'echo "{\"results\": null}"\n'
            'exit 0\n')
        fake_td.chmod(fake_td.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP
                      | stat.S_IXOTH)
        env = {**os.environ, "PATH": f"{fakedir}:{os.environ['PATH']}"}
        listing = json.loads(subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "list", "--since", "2026-06-01"],
            capture_output=True, text=True, check=True).stdout)
        item = next(p for p in listing["pending"]
                    if "quarterly report" in p["raw"])
        payload = {
            "auto_checked": [],
            "decisions": [
                {"key": item["key"], "meeting_dir": item["meeting_dir"],
                 "raw": item["raw"], "action": "todo",
                 "title": item["suggested"]["title"],
                 "description": item["suggested"]["description"],
                 "due": item["suggested"]["due"],
                 "priority": item["suggested"]["priority"]},
            ],
        }
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply"],
            input=json.dumps(payload), capture_output=True, text=True,
            env=env)
        assert out.returncode == 0, out.stderr
        results = json.loads(out.stdout)["results"]
        assert len(results) == 1
        assert results[0]["outcome"] == "created"
        state = json.loads(
            (vault / ".lyt-assistant" / "_action-item-state.json").read_text())
        assert item["key"] in state["items"]
        assert state["items"][item["key"]]["status"] == "todoed"


def test_apply_malformed_decision():
    import shutil
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        payload = {
            "auto_checked": [],
            "decisions": [
                # todo missing "title" must fail this item only
                {"key": "bad1", "meeting_dir": "2026-06-01-standup",
                 "raw": "- [ ] broken", "action": "todo",
                 "description": "no title given"},
                # batch continues: this dismiss must still succeed
                {"key": "ok1", "meeting_dir": "2026-06-01-standup",
                 "raw": "- [ ] fine", "action": "dismiss"},
            ],
        }
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply", "--dry-run"],
            input=json.dumps(payload), capture_output=True, text=True)
        assert out.returncode == 1, out.stderr
        results = {r["key"]: r for r in json.loads(out.stdout)["results"]}
        assert results["bad1"]["outcome"] == "failed"
        assert "title" in results["bad1"]["error"]
        assert results["ok1"]["outcome"] == "dismissed"
        state = json.loads(
            (vault / ".lyt-assistant" / "_action-item-state.json").read_text())
        assert state["items"]["ok1"]["status"] == "dismissed"
        assert "bad1" not in state["items"]
        assert state["last_run"] != "2026-06-02T18:00:00-07:00"


def test_apply_creates_missing_labels():
    """apply must pre-create labels that aren't already personal labels (so
    td task add binds to personal, not un-manageable shared, labels) and pass
    --labels through to task add."""
    import os, shutil, stat
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        fakedir = Path(td_dir) / "fakebin"
        fakedir.mkdir()
        log = Path(td_dir) / "td.log"
        fake_td = fakedir / "td"
        # documentation already exists; proj-x does not -> must be created.
        # task list returns no dupes so the todo is created.
        fake_td.write_text(
            '#!/bin/sh\n'
            'printf "%s\\n" "$*" >> "$TD_LOG"\n'
            'if [ "$1 $2" = "auth status" ]; then exit 0; fi\n'
            'if [ "$1 $2" = "task list" ]; then echo \'{"results":[]}\'; exit 0; fi\n'
            'if [ "$1 $2" = "label list" ]; then '
            'echo \'{"results":[{"name":"documentation","id":"1"}]}\'; exit 0; fi\n'
            'if [ "$1 $2" = "label create" ]; then exit 0; fi\n'
            'if [ "$1 $2" = "task add" ]; then echo "ID: ABC123"; exit 0; fi\n'
            'exit 0\n')
        fake_td.chmod(fake_td.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP
                      | stat.S_IXOTH)
        env = {**os.environ, "PATH": f"{fakedir}:{os.environ['PATH']}",
               "TD_LOG": str(log)}
        payload = {
            "auto_checked": [],
            "decisions": [
                {"key": "k1", "meeting_dir": "2026-06-01-standup",
                 "raw": "- [ ] a", "action": "todo", "title": "T",
                 "description": "D", "due": "", "priority": "p2",
                 "labels": ["proj-load-testing-environment", "documentation"]},
            ],
        }
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply"],
            input=json.dumps(payload), capture_output=True, text=True, env=env)
        assert out.returncode == 0, out.stderr
        data = json.loads(out.stdout)
        assert data["results"][0]["outcome"] == "created"
        # only the missing label is created, not the existing one
        assert data["created_labels"] == ["proj-load-testing-environment"]
        log_text = log.read_text()
        assert "label create --name proj-load-testing-environment" in log_text
        assert "label create --name documentation" not in log_text
        assert "--labels proj-load-testing-environment,documentation" in log_text


def test_apply_labels_malformed_label_list_json():
    """A non-{results:[...]} shape from `td label list` must not crash apply
    (mirrors the fetch_open_titles hardening); labels are still applied."""
    import os, shutil, stat
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        fakedir = Path(td_dir) / "fakebin"
        fakedir.mkdir()
        log = Path(td_dir) / "td.log"
        fake_td = fakedir / "td"
        # label list returns {"results": null} -> must coerce to empty, not crash
        fake_td.write_text(
            '#!/bin/sh\n'
            'printf "%s\\n" "$*" >> "$TD_LOG"\n'
            'if [ "$1 $2" = "auth status" ]; then exit 0; fi\n'
            'if [ "$1 $2" = "task list" ]; then echo \'{"results":[]}\'; exit 0; fi\n'
            'if [ "$1 $2" = "label list" ]; then echo \'{"results":null}\'; exit 0; fi\n'
            'if [ "$1 $2" = "label create" ]; then exit 0; fi\n'
            'if [ "$1 $2" = "task add" ]; then echo "ID: ABC123"; exit 0; fi\n'
            'exit 0\n')
        fake_td.chmod(fake_td.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP
                      | stat.S_IXOTH)
        env = {**os.environ, "PATH": f"{fakedir}:{os.environ['PATH']}",
               "TD_LOG": str(log)}
        payload = {
            "auto_checked": [],
            "decisions": [
                {"key": "k1", "meeting_dir": "2026-06-01-standup",
                 "raw": "- [ ] a", "action": "todo", "title": "T",
                 "description": "D", "due": "", "priority": "p2",
                 "labels": ["on-call"]},
            ],
        }
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply"],
            input=json.dumps(payload), capture_output=True, text=True, env=env)
        assert out.returncode == 0, out.stderr
        data = json.loads(out.stdout)
        assert data["results"][0]["outcome"] == "created"
        assert "--labels on-call" in log.read_text()


def test_apply_labels_must_be_list():
    import shutil
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        payload = {
            "auto_checked": [],
            "decisions": [
                {"key": "k1", "meeting_dir": "2026-06-01-standup",
                 "raw": "- [ ] a", "action": "todo", "title": "T",
                 "description": "D", "due": "", "priority": "p2",
                 "labels": "not-a-list"},
            ],
        }
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply", "--dry-run"],
            input=json.dumps(payload), capture_output=True, text=True)
        assert out.returncode == 1, out.stderr
        results = json.loads(out.stdout)["results"]
        assert results[0]["outcome"] == "failed"
        assert "labels must be a list" in results[0]["error"]


def test_days_since_mutual_exclusion():
    out = subprocess.run(
        [sys.executable, str(HERE / "meeting_action_items.py"),
         "--vault", str(HERE / "test-fixtures" / "vault"),
         "list", "--days", "2", "--since", "2026-06-01"],
        capture_output=True, text=True)
    assert out.returncode != 0
    assert "not both" in out.stderr


def test_dedup_normalize():
    assert mai.dedup_normalize("- [ ] Email Bob!") == "email bob"
    assert mai.dedup_normalize("Email   Bob.") == "email bob"
    assert mai.dedup_normalize("Review PR #1842 (urgent)") == "review pr 1842 urgent"
    # NFKC fold + emoji/punct become separators, not retained
    assert mai.dedup_normalize("Ship — the 🚀 release") == "ship the release"


def test_title_similarity():
    assert mai.title_similarity("Email Bob", "email bob.") == 1.0
    # distinct short title must NOT merge into a longer one (data-loss guard)
    assert mai.title_similarity(
        "Email Bob", "Email Bob about the Q3 contract") < mai.DEDUP_THRESHOLD
    # reworded-but-same significant tokens scores high
    assert mai.title_similarity(
        "follow up with Dave on kafka rollout",
        "follow up with Dave on the kafka rollout") >= mai.DEDUP_THRESHOLD


def test_find_duplicate():
    existing = ["Email Bob about the Q3 contract", "Review the deploy runbook"]
    # normalized-equality match
    assert mai.find_duplicate("review the deploy runbook!", existing) == \
        "Review the deploy runbook"
    # distinct short title is NOT a duplicate (would have been with substring)
    assert mai.find_duplicate("Email Bob", existing) is None
    # nothing matches
    assert mai.find_duplicate("Write the design doc", existing) is None


def test_unknown_action():
    import shutil
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        payload = {
            "auto_checked": [],
            "decisions": [
                {"key": "k1", "meeting_dir": "2026-06-01-standup",
                 "raw": "- [ ] z", "action": "frobnicate"},
            ],
        }
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply", "--dry-run"],
            input=json.dumps(payload), capture_output=True, text=True)
        assert out.returncode == 1, out.stderr
        results = json.loads(out.stdout)["results"]
        assert results[0]["outcome"] == "failed"
        assert "unknown action" in results[0]["error"]


def test_apply_dedup_skips_existing():
    import shutil
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        existing = Path(td_dir) / "existing.json"
        existing.write_text(json.dumps(["Send the quarterly report by Friday"]))
        payload = {"auto_checked": [], "decisions": [
            {"key": "dup1", "meeting_dir": "2026-06-01-standup",
             "raw": "- [ ] Send the quarterly report by Friday",
             "action": "todo", "title": "Send the quarterly report by Friday",
             "description": "d", "due": "Friday", "priority": "p2"}]}
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply", "--dry-run",
             "--existing-todos", str(existing)],
            input=json.dumps(payload), capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        res = json.loads(out.stdout)["results"][0]
        assert res["outcome"] == "duplicate"
        assert res["matched"] == "Send the quarterly report by Friday"
        state = json.loads(
            (vault / ".lyt-assistant" / "_action-item-state.json").read_text())
        assert "dup1" not in state["items"]          # non-terminal: not recorded
        assert state["last_run"] is not None          # run still completes


def test_apply_dedup_distinct_short_title_not_skipped():
    import shutil
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        existing = Path(td_dir) / "existing.json"
        existing.write_text(json.dumps(["Email Bob about the Q3 contract"]))
        payload = {"auto_checked": [], "decisions": [
            {"key": "short1", "meeting_dir": "2026-06-01-standup",
             "raw": "- [ ] Email Bob", "action": "todo", "title": "Email Bob",
             "description": "d", "due": "", "priority": "p2"}]}
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply", "--dry-run",
             "--existing-todos", str(existing)],
            input=json.dumps(payload), capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout)["results"][0]["outcome"] == "created"


def test_apply_dedup_batch_self():
    import shutil
    with tempfile.TemporaryDirectory() as td_dir:
        vault = Path(td_dir) / "vault"
        shutil.copytree(HERE / "test-fixtures" / "vault", vault)
        existing = Path(td_dir) / "existing.json"
        existing.write_text(json.dumps([]))     # nothing pre-existing
        payload = {"auto_checked": [], "decisions": [
            {"key": "a", "meeting_dir": "2026-06-01-standup", "raw": "- [ ] x",
             "action": "todo", "title": "Draft the launch checklist",
             "description": "d", "due": "", "priority": "p2"},
            {"key": "b", "meeting_dir": "2026-06-01-standup", "raw": "- [ ] y",
             "action": "todo", "title": "draft the launch checklist!",
             "description": "d", "due": "", "priority": "p2"}]}
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply", "--dry-run",
             "--existing-todos", str(existing)],
            input=json.dumps(payload), capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        res = {r["key"]: r["outcome"] for r in json.loads(out.stdout)["results"]}
        assert res["a"] == "created"
        assert res["b"] == "duplicate"      # matched the just-created sibling


def _run(args, vault, state_dir, stdin=None):
    import os
    env = {**os.environ, "LYT_STATE_DIR": str(state_dir)}
    return subprocess.run(
        [sys.executable, str(HERE / "meeting_action_items.py"),
         "--vault", str(vault)] + args,
        input=stdin, capture_output=True, text=True, env=env)


def _vault_copy(td_dir):
    import shutil
    vault = Path(td_dir) / "vault"
    shutil.copytree(HERE / "test-fixtures" / "vault", vault)
    return vault


def test_list_legacy_folder_exits_2():
    with tempfile.TemporaryDirectory() as td_dir:
        vault = _vault_copy(td_dir)
        (vault / "meetings" / "2026-06-03-old").mkdir()
        out = _run(["list", "--since", "2026-06-01"], vault, Path(td_dir) / "st")
        assert out.returncode == 2, out.stderr
        assert "migrat" in out.stderr.lower()


def test_apply_exits_3_when_locked():
    with tempfile.TemporaryDirectory() as td_dir:
        vault = _vault_copy(td_dir)
        state_dir = Path(td_dir) / "st"
        state_dir.mkdir()
        (state_dir / "migration.lock").write_text("not-a-pid")
        state_file = vault / ".lyt-assistant" / "_action-item-state.json"
        before = state_file.read_bytes()
        out = _run(["apply", "--dry-run"], vault, state_dir,
                   stdin=json.dumps({"auto_checked": [], "decisions": []}))
        assert out.returncode == 3, out.stderr
        assert "lock" in out.stderr.lower()
        assert state_file.read_bytes() == before


def test_apply_lock_check_expands_state_dir_like_config():
    import os
    with tempfile.TemporaryDirectory() as td_dir:
        vault = _vault_copy(td_dir)
        state_dir = Path(td_dir) / "st"
        state_dir.mkdir()
        (state_dir / "migration.lock").write_text("not-a-pid")
        env = {**os.environ, "HOME": td_dir, "LYT_STATE_DIR": " ~/st \n"}
        out = subprocess.run(
            [sys.executable, str(HERE / "meeting_action_items.py"),
             "--vault", str(vault), "apply", "--dry-run"],
            input=json.dumps({"auto_checked": [], "decisions": []}),
            capture_output=True, text=True, env=env)
        assert out.returncode == 3, out.stderr


def test_apply_legacy_folder_exits_2_and_keeps_last_run():
    with tempfile.TemporaryDirectory() as td_dir:
        vault = _vault_copy(td_dir)
        (vault / "meetings" / "2026-06-03-old").mkdir()
        state_file = vault / ".lyt-assistant" / "_action-item-state.json"
        before = state_file.read_bytes()
        out = _run(["apply", "--dry-run"], vault, Path(td_dir) / "st",
                   stdin=json.dumps({"auto_checked": [], "decisions": []}))
        assert out.returncode == 2, out.stderr
        assert "migrat" in out.stderr.lower()
        assert state_file.read_bytes() == before


def test_extract_text_matches_path_version():
    meetings = sorted((HERE / "test-fixtures" / "vault" / "meetings").rglob("*.md"))
    assert meetings
    for p in meetings:
        assert mai.extract_action_items_text(p.read_text()) == \
            mai.extract_action_items(p)


def test_list_keys_unchanged_after_layout_move():
    with tempfile.TemporaryDirectory() as td_dir:
        out = _run(["list", "--since", "2026-06-01"],
                   HERE / "test-fixtures" / "vault", Path(td_dir) / "st")
        assert out.returncode == 0, out.stderr
        item = next(p for p in json.loads(out.stdout)["pending"]
                    if "quarterly report" in p["raw"])
        raw = "- [ ] **Ian:** Write the quarterly report by Friday"
        assert item["key"] == mai.key_for(
            "2026-06-01-standup", mai.normalize(raw))
        assert item["meeting_dir"] == "2026-06-01-standup"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(fns)} tests passed")
