"""Exercise full-turn integration with real Git changes, never the developer's repository."""

import json
import subprocess
from pathlib import Path

import pytest

from tools.ci.doc_guard.hooks import hook
from tools.ci.doc_guard.review import (
    Snapshot,
    cache,
    confirm,
    confirmed,
    files,
    linked_work,
    report,
    route,
)


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)


def commit(root, message):
    git(root, "add", "--all")
    git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgSign=false",
        "commit",
        "-m",
        message,
    )


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "test")
    git(tmp_path, "init")
    (tmp_path / "docs/plans").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_a.py").write_text("original")
    (tmp_path / "docs/plans/current.md").write_text(
        "|id|state|scope|check|\n|--|--|--|--|\n|A|pending|a|[proof](../../tests/test_a.py)|"
    )
    commit(tmp_path, "start")
    return tmp_path


def event(repo, name, **fields):
    return hook(repo, {"session_id": "test", "hook_event_name": name, **fields})


def test_routes_compose_and_do_not_grant_authority():
    skills, owners = route(["src/tuber_studio/operations/control_specs.py", "deploy/omni/app-compose.yml"])
    assert "tuber-docs-review" in skills and "tuber-control-plane" in skills
    assert "tuber-workstation-release" in skills
    assert "docs/specs/foundation/control-plane.md" in owners
    assert route(["tmp/ignored.log"]) == ([], [])
    assert "tuber-plugin-development" in route(["connectors/new/handler.ts"])[0]
    assert "managing-project-docs" in route(["docs/specs/new.md"])[0]
    for path, owner in {
        "operations/channels/dynamics/life_sources.py": "operations/dynamic-operations.md",
        "operations/channels/attachments/creation.py": "operations/generated-images.md",
        "agent/chat/pictures.py": "operations/generated-images.md",
        "infra/platforms/telegram/__init__.py": "operations/social-transports.md",
        "plugins/telegram/backend/__init__.py": "operations/social-transports.md",
        "plugins/qq/manifest.json": "operations/social-transports.md",
        "plugins/wechat/frontend/index.tsx": "operations/social-transports.md",
        "plugins/bilibili/backend/articles/article_publication.py": "operations/articles.md",
        "plugins/bilibili/backend/comments/mentions.py": "operations/comment-operations.md",
        "plugins/bilibili/backend/messaging/messages.py": "operations/private-messages.md",
        "agent/goals/event_continuation.py": "foundation/agent-runtime.md",
        "agent/tasks/runtime.py": "foundation/agent-runtime.md",
    }.items():
        assert f"docs/specs/{owner}" in route([f"src/tuber_studio/{path}"])[1]


@pytest.mark.parametrize("path", [
    "core/comment_lifecycle.py", "agent/goals/comment_events.py", "agent/goals/event_continuation.py",
    "agent/tasks/edition_sources.py", "agent/tasks/history.py", "agent/chat/executions.py",
    "agent/chat/delivery.py", "agent/chat/lookup/workshop_lookup.py", "persona/memory/daily/visibility.py",
    "persona/memory/recall.py", "persona/memory/episodic_sources.py", "persona/memory/facts.py",
    "persona/memory/account_feedback.py", "plugins/bilibili/backend/video/sightings.py",
    "agent/skills/creation/audience.py", "operations/kernel/closeout_material.py",
])
def test_actual_social_source_consumers_load_existing_lifecycle_guidance(path):
    skills, owners = route([f"src/tuber_studio/{path}"])
    assert "tuber-social-replay" in skills
    assert "docs/specs/operations/comment-operations.md" in owners
    assert "tuber-social-replay" not in route(["src/tuber_studio/agent/chat/models.py"])[0]


@pytest.mark.parametrize("path", [
    "frontend/src/features/operations/VideoStudioPage.tsx",
    "frontend/src/features/operations/VideoSceneEditor.tsx", "frontend/src/features/operations/VideoMotionEditor.tsx",
    "frontend/src/features/operations/videoStudioTypes.ts",
    "src/tuber_studio/app/routes/video_production.py",
    "src/tuber_studio/agent/skills/remotion_publication.py",
])
def test_actual_video_entry_routes_to_video_contract(path):
    assert "docs/specs/operations/video-production.md" in route([path])[1]


@pytest.mark.parametrize(
    "path",
    [
        "src/tuber_studio/agent/skills/remotion_packaging.py",
        "src/tuber_studio/agent/skills/remotion_publication.py",
        "src/tuber_studio/app/routes/video_production.py",
        "src/tuber_studio/app/routes/video_evolution.py",
        "src/tuber_studio/core/video_creation.py",
        "src/tuber_studio/operations/campaigns.py",
        "src/tuber_studio/plugins/bilibili/backend/dynamics/video_activity_rules.json",
        "src/tuber_studio/plugins/bilibili/backend/video/video_upload.py",
        "src/tuber_studio/plugins/bilibili/backend/dynamics/public_activity_catalog.py",
        "src/tuber_studio/plugins/bilibili/backend/video/video_publisher.py",
        "frontend/src/features/operations/VideoPackagingEditor.tsx",
        "frontend/src/features/operations/VideoStudioPage.tsx",
        "frontend/src/features/operations/videoStudioTypes.ts",
        "remotion-studio/src/templates/CodeWalkthrough.tsx",
        "tests/app/test_video_packaging.py",
        "tests/browser/video_packaging_acceptance.py",
    ],
)
def test_video_production_changes_route_to_existing_owners(path):
    skills, owners = route([path])
    assert "tuber-docs-review" in skills
    assert "managing-project-docs" in skills
    assert "docs/specs/operations/video-production.md" in owners
    assert "docs/guides/operations.md" in owners


@pytest.mark.parametrize(
    "path",
    [
        "src/tuber_studio/agent/social/tea_board.py",
        "src/tuber_studio/persona/context/compaction.py",
        "src/tuber_studio/operations/discovery/full_video.py",
        "frontend/src/features/operations/SocialPage.tsx",
        "frontend/src/shared/api/schema.d.ts",
    ],
)
def test_unrelated_changes_do_not_route_to_video_production(path):
    assert "docs/specs/operations/video-production.md" not in route([path])[1]


def test_steering_preserves_start_and_a_late_stop_cannot_erase_a_new_turn(repo):
    first = event(repo, "UserPromptSubmit", turn_id="one", prompt=f"更新{repo}/docs/handoff.md")
    assert "managing-project-docs" in first["hookSpecificOutput"]["additionalContext"]
    (repo / "tests/test_a.py").write_text("early change")
    assert not event(repo, "UserPromptSubmit", turn_id="one", prompt="继续")
    assert not event(repo, "Stop", turn_id="previous")
    assert event(repo, "Stop", turn_id="one")["decision"] == "block"
    event(repo, "UserPromptSubmit", turn_id="two")
    assert not event(repo, "Stop", turn_id="two")


def test_route_after_edit_without_prompt_storage_or_repeated_hints(repo):
    info = event(repo, "UserPromptSubmit", prompt="DO_NOT_STORE docs/handoff.md")
    assert "tuber-workstation-release" in info["hookSpecificOutput"]["additionalContext"]
    assert all("DO_NOT_STORE" not in p.read_text() for p in cache(repo).iterdir())
    (repo / "src").mkdir()
    (repo / "src/control_specs.py").write_text("draft")
    hints = event(repo, "PostToolUse")
    assert "tuber-control-plane" in hints["hookSpecificOutput"]["additionalContext"]
    assert not event(repo, "PostToolUse")
    assert not event(repo, "SubagentStop")
    assert event(repo, "Stop")["decision"] == "block"
    assert not event(repo, "Stop", stop_hook_active=True)


def test_unchanged_dirty_file_does_not_interrupt_question(repo):
    p = repo / "tests/test_a.py"
    p.write_text("preexisting")
    assert not event(repo, "UserPromptSubmit", prompt="What does the policy mean?")
    assert not event(repo, "Stop")
    event(repo, "UserPromptSubmit")
    p.write_text("same length")
    assert event(repo, "Stop")["decision"] == "block"


def test_integrated_review_covers_committed_edits_deletions_and_new_files(repo, capsys):
    original = Snapshot.capture(repo)
    event(repo, "UserPromptSubmit")
    (repo / "tests/test_a.py").write_text("agent one")
    commit(repo, "first contribution")
    (repo / "docs/b.md").write_text("agent two")
    commit(repo, "second contribution")
    (repo / "docs/b.md").unlink()
    (repo / "tests/test_b.py").write_text("untracked")
    assert "docs/b.md" not in files(repo)
    state = Snapshot.capture(repo)
    assert state.since(repo, original) == {"tests/test_a.py", "docs/b.md", "tests/test_b.py"}
    assert list(linked_work(repo, {"tests/test_a.py"}))
    ticket = report(repo, original.head, state)
    assert "A (pending)" in capsys.readouterr().out
    confirm(repo, ticket)
    assert not event(repo, "Stop")
    (repo / "tests/test_b.py").write_text("late result")
    with pytest.raises(ValueError):
        confirm(repo, ticket)
    assert not confirmed(repo, original, Snapshot.capture(repo), ticket.split("-")[0])


def test_late_commit_or_staging_invalidates_review_and_head_only_cannot_cover_turn(repo):
    start = Snapshot.capture(repo)
    p = repo / "tests/test_a.py"
    p.write_text("late")
    state = Snapshot.capture(repo)
    ticket = report(repo, start.head, state)
    git(repo, "add", "tests/test_a.py")
    with pytest.raises(ValueError):
        confirm(repo, ticket)
    p.write_text("new")
    with pytest.raises(ValueError, match="Staged"):
        report(repo, start.head, Snapshot.capture(repo))
    commit(repo, "late")
    now = Snapshot.capture(repo)
    ticket = report(repo, now.head, now)
    confirm(repo, ticket)
    assert not confirmed(repo, start, now, ticket.split("-")[0])
    assert not event(repo, "Stop", stop_hook_active=True)


def test_sessions_keep_separate_reviews_and_reject_foreign_confirmation(repo, monkeypatch):
    start = Snapshot.capture(repo)
    event(repo, "UserPromptSubmit", turn_id="same")
    event(repo, "UserPromptSubmit", turn_id="same", session_id="other")
    (repo / "tests/test_a.py").write_text("both sessions saw this")
    state = Snapshot.capture(repo)
    first = report(repo, start.head, state)
    monkeypatch.setenv("CODEX_THREAD_ID", "other")
    second = report(repo, start.head, state)
    assert first != second
    with pytest.raises(ValueError, match="another session"):
        confirm(repo, first)
    monkeypatch.setenv("CODEX_THREAD_ID", "unrelated")
    with pytest.raises(ValueError, match="not active"):
        confirm(repo, second)
    monkeypatch.setenv("CODEX_THREAD_ID", "test")
    confirm(repo, first)
    assert not event(repo, "Stop", turn_id="same")
    assert event(repo, "Stop", turn_id="same", session_id="other")["decision"] == "block"


def test_new_turn_and_child_events_cannot_reuse_or_close_parent_review(repo):
    state = Snapshot.capture(repo)
    event(repo, "UserPromptSubmit", turn_id="early")
    previous = report(repo, state.head, state)
    confirm(repo, previous)
    event(repo, "UserPromptSubmit", turn_id="late")
    with pytest.raises(ValueError, match="another session"):
        confirm(repo, previous)
    (repo / "tests/test_a.py").write_text("current work")
    assert not event(repo, "UserPromptSubmit", turn_id="child", agent_id="worker")
    assert not event(repo, "Stop", turn_id="late", agent_id="worker")
    assert not event(repo, "Stop", turn_id="early", stop_hook_active=True)
    assert not event(repo, "Stop")
    assert event(repo, "Stop", turn_id="late")["decision"] == "block"
    assert not event(repo, "Stop", turn_id="late")


def test_branch_checkout_and_index_bind_ticket_even_with_unchanged_commit(repo):
    state = Snapshot.capture(repo)
    original = report(repo, state.head, state)
    git(repo, "switch", "-c", "branch-at-same-commit")
    with pytest.raises(ValueError, match="No matching"):
        confirm(repo, original)
    git(repo, "switch", "--detach")
    detached = Snapshot.capture(repo)
    ticket = report(repo, state.head, detached)
    linked = repo / "linked"
    git(repo, "worktree", "add", "--detach", str(linked), state.head)
    other = Snapshot.capture(linked)
    assert other.head == detached.head and other.branch == detached.branch
    assert other.ticket(state.head, ticket.split("-")[0]) != ticket
    with pytest.raises(ValueError, match="No matching"):
        confirm(linked, ticket)
    (repo / "unrouted.txt").write_text("unrelated staged update")
    git(repo, "add", "unrouted.txt")
    with pytest.raises(ValueError, match="No matching"):
        confirm(repo, ticket)


def test_explicit_stop_task_for_hook_without_thread_environment(repo, monkeypatch):
    monkeypatch.delenv("CODEX_THREAD_ID")
    start = Snapshot.capture(repo)
    event(repo, "UserPromptSubmit", turn_id="fallback")
    (repo / "tests/test_a.py").write_text("changed")
    reason = event(repo, "Stop", turn_id="fallback")["reason"]
    task = reason.split("--task ")[1][:20]
    final = Snapshot.capture(repo)
    ticket = report(repo, start.head, final, task=task)
    confirm(repo, ticket)
    assert confirmed(repo, start, final, task)
    with pytest.raises(ValueError):
        report(repo, start.head, final, task="../invalid")


def test_configured_events_are_valid_json_and_respect_hook_boundaries():
    path = Path(__file__).resolve().parents[2] / ".codex/hooks.json"
    events = json.loads(path.read_text("utf-8"))["hooks"]
    assert set(events) == {"UserPromptSubmit", "PostToolUse", "Stop"}
    for definitions in events.values():
        command = definitions[0]["hooks"][0]
        assert command["type"] == "command" and command["timeout"] > 0
        assert all("doc_guard" in command[key] for key in ["command", "commandWindows"])
