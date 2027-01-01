"""Bind review to one repository state, including work left by other contributors."""

import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from .checks import POLICY, matches
from .markdown import parse, resolve


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root).decode("utf-8", errors="surrogateescape")


def paths(root, *args):
    return set(git(root, *args).rstrip("\0").split("\0")) - {""}


def files(root):
    return {
        name
        for name in paths(root, "ls-files", "-co", "--exclude-standard", "-z")
        if (root / name).is_file() and not (root / name).is_symlink()
    }


def revision(root, ref):
    return git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").strip()


def route(names, policy=POLICY):
    selected = {n for n in names if matches(n, policy["review"]["include"])}
    if not selected:
        return [], []
    skills = {policy["review"]["skill"]}
    owners = set(policy["review"]["owners"])
    for rule in policy["rule"]:
        if any(matches(n, rule["paths"]) for n in selected):
            skills.update(rule.get("skills", []))
            skills.update(rule.get("optional_skills", []))
            owners.update(rule["owners"])
    return sorted(skills), sorted(owners)


def diff(root, base, *args):
    return paths(root, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", *args, base, "--")


def content(path):
    if path.is_symlink():
        return "link:" + str(path.readlink())
    if path.is_file():
        with path.open("rb") as fp:
            return hashlib.file_digest(fp, "sha256").hexdigest()
    return "absent"


@dataclass
class Snapshot:
    head: str
    changes: dict[str, str]
    branch: str
    checkout: str

    @classmethod
    def capture(cls, root):
        head = revision(root, "HEAD")
        branch = git(root, "rev-parse", "--symbolic-full-name", "HEAD").strip()
        git_dir = git(root, "rev-parse", "--absolute-git-dir").strip()
        checkout = hashlib.sha256(os.fsencode(git_dir)).hexdigest()
        names = diff(root, head) | paths(root, "ls-files", "-o", "--exclude-standard", "-z")
        staged = diff(root, head, "--cached")
        # Detect a staged version which differs from the working copy, even after a partial restore.
        index = {}
        if staged:
            for entry in git(root, "ls-files", "-s", "-z").split("\0"):
                if entry:
                    info, name = entry.split("\t", 1)
                    if name in staged:
                        index[name] = info
        return cls(
            head,
            {
                name: content(root / name)
                + (":staged:" + index.get(name, "deleted") if name in staged else "")
                for name in names | staged
                if name in staged or matches(name, POLICY["review"]["include"])
            },
            branch,
            checkout,
        )

    def since(self, root, previous):
        committed = diff(root, previous.head, self.head) if previous.head != self.head else set()
        return committed | {
            name
            for name in self.changes.keys() | previous.changes.keys()
            if self.changes.get(name) != previous.changes.get(name)
        }

    def ticket(self, base, task):
        data = json.dumps([task, base, asdict(self)], sort_keys=True)
        return task + "-" + hashlib.sha256(data.encode()).hexdigest()[:20]


def cache(root):
    folder = Path(git(root, "rev-parse", "--absolute-git-dir").strip()) / "doc-review"
    folder.mkdir(exist_ok=True)
    return folder


def save(path, data):
    # No prompts, report text or file contents. Atomically replace bounded, checkout-local state.
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as fp:
        json.dump(data, fp)
    os.replace(fp.name, path)


def load(path):
    return json.loads(path.read_bytes()) if path.exists() else {}


def linked_work(root, changed):
    """Trace edits to a plan row through its proof, even when no plan file was edited."""
    for path in POLICY["documents"]["plans"]:
        if not (root / path).is_file():
            continue
        doc = parse(path, (root / path).read_text("utf-8-sig"))
        implicated = {
            line
            for line, link in doc.links
            if (item := resolve(path, link)) and item[0] in changed and item[0] != path
        }
        for line, _, row in doc.rows:
            if line in implicated:
                yield f"{path}:{line} {row[0]}" + (f" ({row[1]})" if len(row) == 4 else "")


def session_file(folder, session):
    return folder / (hashlib.sha256(session.encode()).hexdigest() + ".turn")


def current_task(root, requested=None):
    session = os.environ.get("CODEX_THREAD_ID")
    active = load(session_file(cache(root), session)).get("task") if session else None
    if active and requested and active != requested:
        raise ValueError("This ticket belongs to another session or task. Review the active task.")
    task = requested or active or secrets.token_hex(10)
    if not re.fullmatch(r"[0-9a-f]{20}", task):
        raise ValueError("Invalid review task.")
    if session and task != active and (cache(root) / (task + ".task")).exists():
        raise ValueError("This task is not active for the current session.")
    return task


def report(root, base, state, *, task=None):
    task = current_task(root, task)
    changed = diff(root, base, state.head) | state.changes.keys()
    skills, owners = route(changed)
    print(f"Review {base[:10]}..{state.head[:10]} + working tree ({len(changed)} paths)")
    print("Skills:", ", ".join(skills))
    for owner in owners:
        print("  ", "changed" if owner in changed else "inspect", owner)
    for item in linked_work(root, changed):
        print("  verify scope", item)
    for prefix in ("src/", "frontend/", "docs/", ".agents/", "tests/", "evaluations/results/"):
        names = sorted(n for n in changed if n.startswith(prefix))
        if names:
            print(f"{prefix} ({len(names)}):", ", ".join(names[:6]), "..." if len(names) > 6 else "")
    overlap = diff(root, state.head, "--cached") & paths(root, "diff", "--name-only", "-z")
    if overlap:
        raise ValueError("Staged and working versions differ: " + ", ".join(sorted(overlap)))
    if state != Snapshot.capture(root):
        raise ValueError("The tree changed during validation. Review again.")
    ticket = state.ticket(base, task)
    save(cache(root) / (task + ".review"), {"base": base, "ticket": ticket, "confirmed": False})
    print("Compare scope, actual evidence and outstanding work before confirming.")
    print("uv run --locked python -m tools.ci.doc_guard confirm", ticket)
    return ticket


def confirm(root, ticket):
    task = current_task(root, ticket.partition("-")[0])
    path = cache(root) / (task + ".review")
    result = load(path)
    if result.get("ticket") != ticket or Snapshot.capture(root).ticket(result["base"], task) != ticket:
        raise ValueError("No matching review for this tree. Run review again.")
    save(path, result | {"confirmed": True})


def confirmed(root, initial, final, task):
    result = load(cache(root) / (task + ".review"))
    if not result.get("confirmed") or final.ticket(result["base"], task) != result["ticket"]:
        return False
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", result["base"], initial.head], cwd=root, check=False
        ).returncode
        == 0
    )
