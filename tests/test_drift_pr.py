"""SC7 workflow helper (scripts/drift_pr.py) and .github/workflows/price-drift.yml.

A fake runner records every gh/git command and answers the read-only ones, so no
test touches the network or a real repository.
"""

import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import drift_pr  # noqa: E402

FP_OLD = "a" * 64
FP_NEW = "b" * 64

# Commands that only read state. Anything else counts as a change.
READ_ONLY = {("gh", "pr", "list"), ("gh", "pr", "view"), ("gh", "issue", "list"),
             ("gh", "label", "list"), ("gh", "repo", "view")}
READ_ONLY_GIT = {"diff", "rev-parse", "log"}

BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
SHA_START = "1" * 40     # the commit the job checked out (and drift_check read)
SHA_BRANCH = "2" * 40    # tip of origin/automation/price-drift


class FakeRunner:
    def __init__(self, prs=None, comments=None, issues=None, labels=None, diff_rc=1,
                 base_sha=SHA_START, branch_authors=None, drift_issues=None, pr_error=None,
                 pr_url="https://github.com/o/r/pull/12"):
        self.calls: list[list[str]] = []
        self.files: dict[int, str] = {}  # call index -> --body-file / -F content
        # gh pr list --state all: PRs without an explicit state are open.
        self.prs = [dict({"state": "OPEN"}, **p) for p in (prs or [])]
        self.comments = comments or []
        self.issues = issues or []
        self.labels = labels or []
        self.diff_rc = diff_rc
        self.base_sha = base_sha            # origin/<base> after the fetch
        self.branch_authors = branch_authors if branch_authors is not None else [BOT_EMAIL]
        self.drift_issues = drift_issues or []  # open issues labelled price-drift
        self.pr_error = pr_error                # stderr of a failing gh pr create/edit
        self.pr_url = pr_url                    # stdout of a successful gh pr create

    def __call__(self, cmd, cwd=None):
        cmd = list(cmd)
        assert all(isinstance(a, str) for a in cmd)
        self.calls.append(cmd)
        for flag in ("--body-file", "-F"):
            if flag in cmd:
                self.files[len(self.calls) - 1] = Path(cmd[cmd.index(flag) + 1]).read_text()
        head = tuple(cmd[:3])
        if head == ("gh", "pr", "list"):
            return drift_pr.Result(0, json.dumps(self.prs))
        if head == ("gh", "pr", "view"):
            return drift_pr.Result(0, json.dumps({"comments": self.comments}))
        if head == ("gh", "issue", "list"):
            label = cmd[cmd.index("--label") + 1] if "--label" in cmd else None
            return drift_pr.Result(0, json.dumps(self.drift_issues if label == "price-drift"
                                                 else self.issues))
        if head in (("gh", "pr", "create"), ("gh", "pr", "edit")):
            if self.pr_error is not None:
                return drift_pr.Result(1, "", self.pr_error)
            return drift_pr.Result(0, self.pr_url + "\n" if head[2] == "create" else "")
        if head == ("gh", "label", "list"):
            return drift_pr.Result(0, json.dumps([{"name": n} for n in self.labels]))
        if head == ("gh", "repo", "view"):
            return drift_pr.Result(0, "main\n")
        if cmd[:2] == ["git", "diff"]:
            return drift_pr.Result(self.diff_rc)
        if cmd[:2] == ["git", "rev-parse"]:
            ref = cmd[-1]
            if ref == "HEAD":
                return drift_pr.Result(0, SHA_START + "\n")
            if ref.endswith("/" + drift_pr.BRANCH):
                return drift_pr.Result(0, SHA_BRANCH + "\n")
            return drift_pr.Result(0, self.base_sha + "\n")
        if cmd[:2] == ["git", "log"]:
            return drift_pr.Result(0, "".join(a + "\n" for a in self.branch_authors))
        return drift_pr.Result(0)

    def mutating(self):
        return [c for c in self.calls if tuple(c[:3]) not in READ_ONLY
                and not (c[0] == "git" and c[1] in READ_ONLY_GIT)]

    def find(self, *prefix):
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


@pytest.fixture
def env(tmp_path):
    """A fake checkout with prices.json and drift_check outputs."""
    repo = tmp_path / "repo"
    repo.mkdir()
    table = json.loads((REPO / "prices.json").read_text())
    (repo / "prices.json").write_text(json.dumps(table, indent=2) + "\n")
    proposal = json.loads(json.dumps(table))
    proposal["notes"] = "changed by the proposal"
    out = tmp_path / "out"
    out.mkdir()
    (out / "proposal.json").write_text(json.dumps(proposal, indent=2) + "\n")

    def run(exit_code, runner, fingerprint=FP_NEW, expiry_warning=False,
            expires_on="2026-12-29", md=None, **extra):
        report = {
            "checked_at": "2026-11-20T05:37:00Z", "verified_at": "2026-11-14",
            "max_age_days": 45, "expires_on": expires_on, "days_to_expiry": 9,
            "expiry_warning": expiry_warning, "threshold_pct": 5.0,
            "significant": [{"provider": "openai", "tier": "tier_fast", "model_id": "gpt-6-luna",
                             "field": "input_price_per_1m", "table": 0.10, "feed": 0.12,
                             "pct": 20.0}] if exit_code == 10 else [],
            "minor": [], "fetch_failed": [], "manual": ["groq", "qwen"],
            "fingerprint": fingerprint,
        }
        report.update(extra)
        (out / "drift.json").write_text(json.dumps(report))
        body = md if md is not None else (
            "## Price drift\n\n| openai | `$(rm -rf /)` \"quoted\" |\n\n"
            f"<!-- sc7-fingerprint: {fingerprint} -->\n")
        (out / "drift.md").write_text(body)
        return drift_pr.main([
            "--exit-code", str(exit_code), "--json", str(out / "drift.json"),
            "--md", str(out / "drift.md"), "--proposal", str(out / "proposal.json"),
            "--repo-dir", str(repo), "--base", "main",
        ], runner=runner)

    run.repo = repo
    run.proposal = out / "proposal.json"
    return run


def _no_merge(runner):
    for c in runner.calls:
        joined = " ".join(c)
        assert "merge" not in c and "--auto" not in c and "approve" not in c, joined
        assert not (c[:3] == ["gh", "pr", "review"]), joined


# ── exit 10 ──────────────────────────────────────────────────────────────────

def test_drift_no_open_pr_creates_branch_commit_push_and_pr(env):
    r = FakeRunner()
    assert env(10, r) == 0
    m = r.mutating()
    kinds = [c[:2] if c[0] == "git" else c[:3] for c in m]
    assert kinds == [
        ["gh", "auth", "setup-git"],
        ["git", "fetch"], ["git", "checkout"], ["git", "config"], ["git", "config"],
        ["git", "add"], ["git", "commit"], ["git", "push"],
        ["gh", "label", "create"], ["gh", "label", "create"], ["gh", "pr", "create"],
    ]
    assert ["git", "checkout", "-B", "automation/price-drift", "origin/main"] in m
    assert ["git", "config", "user.name", "github-actions[bot]"] in m
    assert ["git", "push", "--force", "origin", "HEAD:refs/heads/automation/price-drift"] in m
    assert (env.repo / "prices.json").read_text() == env.proposal.read_text()
    create = r.find("gh", "pr", "create")[0]
    assert create[create.index("--head") + 1] == "automation/price-drift"
    assert create[create.index("--base") + 1] == "main"
    labels = [create[i + 1] for i, a in enumerate(create) if a == "--label"]
    assert labels == ["price-drift", "needs-human-verification"]
    assert {c[3] for c in r.find("gh", "label", "create")} == {"price-drift", "needs-human-verification"}
    # The only push is to the automation branch.
    assert all("automation/price-drift" in " ".join(c) for c in r.find("git", "push"))
    _no_merge(r)


def test_drift_existing_labels_are_not_recreated(env):
    r = FakeRunner(labels=["price-drift", "needs-human-verification"])
    assert env(10, r) == 0
    assert r.find("gh", "label", "create") == []
    assert len(r.find("gh", "pr", "create")) == 1


def test_drift_same_fingerprint_changes_nothing(env):
    r = FakeRunner(prs=[{"number": 7, "url": "u", "body": f"x\n<!-- sc7-fingerprint: {FP_NEW} -->\n"}])
    before = (env.repo / "prices.json").read_text()
    assert env(10, r) == 0
    assert r.mutating() == []
    assert not any(c[0] == "git" for c in r.calls)
    assert (env.repo / "prices.json").read_text() == before


@pytest.mark.parametrize("state", ["CLOSED", "MERGED"])
def test_drift_closed_or_merged_pr_with_same_fingerprint_is_not_reopened(env, state):
    # A human rejected (closed) the drift PR, or merged a different value: the
    # same drift must not come back as a new PR every day.
    r = FakeRunner(prs=[{"number": 7, "url": "u", "state": state,
                         "body": f"x\n<!-- sc7-fingerprint: {FP_NEW} -->\n"}])
    assert env(10, r) == 0
    lst = r.find("gh", "pr", "list")[0]
    assert lst[lst.index("--state") + 1] == "all"
    assert r.mutating() == []
    assert not any(c[0] == "git" for c in r.calls)


def test_drift_same_fingerprint_on_an_older_closed_pr_is_not_reopened(env):
    r = FakeRunner(prs=[{"number": 9, "url": "u", "state": "CLOSED",
                         "body": f"<!-- sc7-fingerprint: {FP_OLD} -->"},
                        {"number": 7, "url": "u", "state": "CLOSED",
                         "body": f"<!-- sc7-fingerprint: {FP_NEW} -->"}])
    assert env(10, r) == 0
    assert r.mutating() == []


def test_drift_closed_pr_with_different_fingerprint_opens_a_new_pr(env):
    r = FakeRunner(prs=[{"number": 7, "url": "u", "state": "CLOSED",
                         "body": f"<!-- sc7-fingerprint: {FP_OLD} -->"}],
                   labels=["price-drift", "needs-human-verification"])
    assert env(10, r) == 0
    assert len(r.find("gh", "pr", "create")) == 1
    assert r.find("gh", "pr", "edit") == []         # the closed PR is left alone
    assert r.find("gh", "pr", "comment") == []
    assert r.find("git", "push")[0][2] == "--force"
    _no_merge(r)


# ── human commits on the drift branch (review finding 3) ─────────────────────

def test_drift_branch_with_human_commit_is_not_reset_and_gets_one_comment(env):
    pr = {"number": 7, "url": "u", "body": f"<!-- sc7-fingerprint: {FP_OLD} -->"}
    r = FakeRunner(prs=[pr], branch_authors=[BOT_EMAIL, "alice@example.com"])
    before = (env.repo / "prices.json").read_text()
    assert env(10, r) == 0
    assert r.find("git", "checkout") == [] and r.find("git", "commit") == []
    assert r.find("git", "push") == [] and r.find("gh", "pr", "edit") == []
    assert (env.repo / "prices.json").read_text() == before
    comments = r.find("gh", "pr", "comment")
    assert len(comments) == 1 and comments[0][3] == "7" and "--body-file" in comments[0]
    text = r.files[r.calls.index(comments[0])]
    assert f"<!-- sc7-newer-drift: {FP_NEW} -->" in text
    assert "openai" in text and "input_price_per_1m" in text and "0.1 → 0.12" in text
    assert "reconcile" in text
    _no_merge(r)

    # Next day, same newer drift: the marker dedupes the comment.
    r2 = FakeRunner(prs=[pr], branch_authors=["alice@example.com"],
                    comments=[{"body": text}, {"body": "human: looking"}])
    assert env(10, r2) == 0
    assert r2.find("gh", "pr", "comment") == [] and r2.find("git", "push") == []


def test_drift_branch_with_only_automation_commits_is_reset(env):
    r = FakeRunner(prs=[{"number": 7, "url": "u", "body": f"<!-- sc7-fingerprint: {FP_OLD} -->"}],
                   branch_authors=[BOT_EMAIL, BOT_EMAIL.upper()])
    assert env(10, r) == 0
    assert ["git", "checkout", "-B", "automation/price-drift", "origin/main"] in r.calls
    assert len(r.find("git", "push")) == 1 and len(r.find("gh", "pr", "edit")) == 1
    assert r.find("gh", "pr", "comment") == []


# ── base moved during the run (review finding 4) ─────────────────────────────

def test_drift_skips_when_base_moved_since_checkout(env, capsys):
    r = FakeRunner(base_sha="3" * 40)
    before = (env.repo / "prices.json").read_text()
    assert env(10, r, expiry_warning=True) == 0
    assert r.find("git", "checkout") == [] and r.find("git", "push") == []
    assert r.find("gh", "pr", "create") == []
    # The drift step was skipped, but the expiry warning still runs (2026-12-08 fix).
    assert [c[c.index("--label") + 1] for c in r.find("gh", "issue", "create")] == ["price-expiry"]
    assert (env.repo / "prices.json").read_text() == before
    out = capsys.readouterr().out
    assert "moved" in out and "next run" in out
    # It compared the checked-out commit with origin/main after fetching it.
    fetch = r.calls.index(r.find("git", "fetch")[0])
    assert r.calls.index(["git", "rev-parse", "HEAD"]) < fetch
    assert r.calls.index(["git", "rev-parse", "origin/main"]) > fetch


# ── push credentials (review finding 7) ──────────────────────────────────────

def test_push_uses_gh_credential_helper_set_up_first(env):
    r = FakeRunner()
    assert env(10, r) == 0
    setup = r.calls.index(["gh", "auth", "setup-git"])
    assert setup < r.calls.index(r.find("git", "fetch")[0])
    assert setup < r.calls.index(r.find("git", "push")[0])
    # The token is never put on a command line.
    assert not any("GH_TOKEN" in a or "x-access-token" in a for c in r.calls for a in c)


def test_drift_new_fingerprint_updates_branch_and_edits_body(env):
    r = FakeRunner(prs=[{"number": 7, "url": "u", "body": f"<!-- sc7-fingerprint: {FP_OLD} -->"}],
                   labels=["price-drift", "needs-human-verification"])
    assert env(10, r) == 0
    pushes = r.find("git", "push")
    # Only automation commits on the branch: it is reset, and the push is leased on
    # the tip we inspected, so a human push in between is never overwritten.
    assert pushes == [["git", "push", f"--force-with-lease=refs/heads/automation/price-drift:{SHA_BRANCH}",
                       "origin", "HEAD:refs/heads/automation/price-drift"]]
    assert r.find("git", "log")[0][-1] == "origin/main..origin/automation/price-drift"
    assert r.find("gh", "pr", "create") == []
    edits = r.find("gh", "pr", "edit")
    assert len(edits) == 1 and edits[0][3] == "7"
    idx = r.calls.index(edits[0])
    assert f"<!-- sc7-fingerprint: {FP_NEW} -->" in r.files[idx]
    _no_merge(r)


def test_body_is_passed_by_file_never_inline(env):
    r = FakeRunner()
    assert env(10, r) == 0
    create = r.find("gh", "pr", "create")[0]
    assert "--body" not in create and "--body-file" in create
    body = r.files[r.calls.index(create)]
    assert "`$(rm -rf /)` \"quoted\"" in body
    assert not any("rm -rf" in a for c in r.calls for a in c)


def test_body_gets_fingerprint_marker_if_markdown_lacks_it(env):
    r = FakeRunner()
    assert env(10, r, md="## Drift without a marker\n") == 0
    body = r.files[r.calls.index(r.find("gh", "pr", "create")[0])]
    assert drift_pr.fingerprint_in(body) == FP_NEW


def test_commit_message_by_file_and_says_unverified(env):
    r = FakeRunner()
    assert env(10, r) == 0
    commit = r.find("git", "commit")[0]
    msg = r.files[r.calls.index(commit)]
    assert "NOT verified" in msg and FP_NEW in msg


def test_drift_refuses_proposal_that_touches_verified_at(env):
    p = json.loads(env.proposal.read_text())
    p["verified_at"] = "2099-01-01"
    env.proposal.write_text(json.dumps(p))
    r = FakeRunner()
    assert env(10, r) == 1
    assert r.find("git", "commit") == [] and r.find("git", "push") == []
    assert r.find("gh", "pr", "create") == []


def test_drift_missing_proposal_fails(env):
    env.proposal.unlink()
    r = FakeRunner()
    assert env(10, r) == 1
    assert r.mutating() == []


def test_drift_identical_proposal_pushes_nothing(env):
    r = FakeRunner(diff_rc=0)
    assert env(10, r) == 0
    assert r.find("git", "commit") == [] and r.find("git", "push") == []
    assert r.find("gh", "pr", "create") == []


def test_drift_without_base_queries_default_branch(env):
    env(10, FakeRunner())  # writes the drift outputs
    out = env.repo.parent / "out"
    r = FakeRunner()
    assert drift_pr.main(["--exit-code", "10", "--json", str(out / "drift.json"),
                          "--md", str(out / "drift.md"), "--proposal", str(env.proposal),
                          "--repo-dir", str(env.repo)], runner=r) == 0
    assert r.find("gh", "repo", "view")
    assert ["git", "checkout", "-B", "automation/price-drift", "origin/main"] in r.calls


def test_drift_bad_fingerprint_fails(env):
    r = FakeRunner()
    assert env(10, r, fingerprint="") == 1
    assert r.mutating() == []


# ── exit 0 ───────────────────────────────────────────────────────────────────

def test_clear_comments_once_on_open_pr(env):
    r = FakeRunner(prs=[{"number": 7, "url": "u", "body": ""}])
    assert env(0, r) == 0
    comments = r.find("gh", "pr", "comment")
    assert len(comments) == 1 and comments[0][3] == "7" and "--body-file" in comments[0]
    text = r.files[r.calls.index(comments[0])]
    assert drift_pr.CLEARED_MARKER in text
    assert r.find("gh", "pr", "close") == []
    _no_merge(r)

    # Next run: the last comment already says so -> no second comment.
    r2 = FakeRunner(prs=[{"number": 7, "url": "u", "body": ""}],
                    comments=[{"body": "human note"}, {"body": text}])
    assert env(0, r2) == 0
    assert r2.find("gh", "pr", "comment") == []
    assert r2.mutating() == []


def test_clear_comments_once_per_pr_even_after_later_comments(env):
    r = FakeRunner(prs=[{"number": 7, "url": "u", "body": ""}],
                   comments=[{"body": drift_pr.CLEARED_MARKER}, {"body": "human: reopened drift?"}])
    assert env(0, r) == 0
    assert r.find("gh", "pr", "comment") == []


def test_clear_ignores_closed_drift_prs(env):
    r = FakeRunner(prs=[{"number": 7, "url": "u", "body": "", "state": "CLOSED"}])
    assert env(0, r) == 0
    assert r.mutating() == []


def test_clear_without_open_pr_does_nothing(env):
    r = FakeRunner()
    assert env(0, r) == 0
    assert r.mutating() == []
    assert not any(c[0] == "git" for c in r.calls)


# ── exit 2 / other ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("code", [1, 3])
def test_failure_exit_codes_fail_and_create_nothing(env, code, capsys):
    r = FakeRunner(prs=[{"number": 7, "url": "u", "body": ""}])
    assert env(code, r, expiry_warning=True) == 1
    assert r.calls == []
    out = capsys.readouterr().out
    assert "::error::" in out and "No PR or issue was opened" in out


def test_exit_2_fails_but_still_handles_expiry(env, capsys):
    # A long feed outage must not hide the expiry: the job fails (exit 1), no PR
    # is touched, but the price-expiry issue is still opened.
    r = FakeRunner(prs=[{"number": 7, "url": "u", "body": ""}])
    assert env(2, r, expiry_warning=True) == 1
    assert len(r.find("gh", "issue", "create")) == 1
    assert not any(c[:2] == ["gh", "pr"] for c in r.calls)
    assert not any(c[0] == "git" for c in r.calls)
    out = capsys.readouterr().out
    assert "::error::" in out and "No drift PR was opened" in out


def test_exit_2_with_invalid_table_json_touches_nothing(env, tmp_path):
    (tmp_path / "err.json").write_text('{"error": "price table invalid: x"}')
    (tmp_path / "err.md").write_text("failed\n")
    r = FakeRunner()
    assert drift_pr.main(["--exit-code", "2", "--json", str(tmp_path / "err.json"),
                          "--md", str(tmp_path / "err.md"), "--proposal", "x"], runner=r) == 1
    assert r.mutating() == []
    # And with no JSON at all.
    assert drift_pr.main(["--exit-code", "2", "--json", str(tmp_path / "none.json"),
                          "--md", str(tmp_path / "none.md"), "--proposal", "x"], runner=r) == 1
    assert r.mutating() == []


def test_unreadable_json_fails(env, tmp_path):
    r = FakeRunner()
    assert drift_pr.main(["--exit-code", "0", "--json", str(tmp_path / "missing.json"),
                          "--md", str(tmp_path / "missing.md"), "--proposal", "x"], runner=r) == 1
    assert r.calls == []


def test_command_failure_is_reported_without_crash(env, capsys):
    class Failing(FakeRunner):
        def __call__(self, cmd, cwd=None):
            res = super().__call__(cmd, cwd)
            if cmd[:3] == ["gh", "pr", "create"]:
                return drift_pr.Result(1, "", "boom")
            return res
    r = Failing()
    assert env(10, r) == 1
    assert "boom" in capsys.readouterr().out


# ── expiry issue ─────────────────────────────────────────────────────────────

def test_expiry_issue_created_with_label(env):
    r = FakeRunner()
    assert env(0, r, expiry_warning=True) == 0
    create = r.find("gh", "issue", "create")
    assert len(create) == 1
    c = create[0]
    assert c[c.index("--title") + 1] == "Price table expires on 2026-12-29"
    assert c[c.index("--label") + 1] == "price-expiry" and "--body-file" in c
    assert [x[3] for x in r.find("gh", "label", "create")] == ["price-expiry"]


def test_expiry_issue_deduped_by_title(env):
    r = FakeRunner(labels=["price-expiry"])
    assert env(0, r, expiry_warning=True) == 0
    body = r.files[r.calls.index(r.find("gh", "issue", "create")[0])]
    issue = {"number": 3, "title": "Price table expires on 2026-12-29", "body": body}

    same = FakeRunner(issues=[issue])
    assert env(0, same, expiry_warning=True) == 0
    assert same.mutating() == []

    changed = FakeRunner(issues=[dict(issue, body="old text")])
    assert env(0, changed, expiry_warning=True) == 0
    assert changed.find("gh", "issue", "create") == []
    edits = changed.find("gh", "issue", "edit")
    assert len(edits) == 1 and edits[0][3] == "3" and "--body-file" in edits[0]


def test_expiry_body_does_not_change_day_to_day(env):
    r = FakeRunner(labels=["price-expiry"])
    assert env(0, r, expiry_warning=True, days_to_expiry=9) == 0
    body = r.files[r.calls.index(r.find("gh", "issue", "create")[0])]
    assert "2026-12-29" in body and "day(s) left" not in body
    # The next day only days_to_expiry changes: the issue is not edited.
    nxt = FakeRunner(issues=[{"number": 3, "title": "Price table expires on 2026-12-29", "body": body}])
    assert env(0, nxt, expiry_warning=True, days_to_expiry=8) == 0
    assert nxt.mutating() == []


def test_expiry_closes_older_issues(env):
    r = FakeRunner(labels=["price-expiry"], issues=[
        {"number": 1, "title": "Price table expires on 2026-10-01", "body": ""},
        {"number": 2, "title": "Price table expires on 2026-12-29", "body": ""},
    ])
    assert env(0, r, expiry_warning=True) == 0
    closes = r.find("gh", "issue", "close")
    assert len(closes) == 1 and closes[0][3] == "1" and "--comment" in closes[0]
    assert r.find("gh", "issue", "create") == []
    assert [c[3] for c in r.find("gh", "issue", "edit")] == ["2"]


def test_expiry_cleared_after_reverification_closes_old_issue(env):
    r = FakeRunner(issues=[{"number": 1, "title": "Price table expires on 2026-12-29", "body": ""}])
    assert env(0, r, expiry_warning=False, expires_on="2027-02-10") == 0
    assert [c[3] for c in r.find("gh", "issue", "close")] == ["1"]
    assert r.find("gh", "issue", "create") == []


def test_expiry_no_warning_no_issues_changes_nothing(env):
    r = FakeRunner()
    assert env(0, r) == 0
    assert r.mutating() == []


def test_expiry_invalid_date_is_ignored(env):
    r = FakeRunner()
    assert env(0, r, expiry_warning=True, expires_on="soon; rm -rf /") == 0
    assert r.mutating() == []


def test_expiry_handled_alongside_drift(env):
    r = FakeRunner()
    assert env(10, r, expiry_warning=True) == 0
    assert len(r.find("gh", "pr", "create")) == 1
    assert len(r.find("gh", "issue", "create")) == 1
    _no_merge(r)


def test_default_runner_is_subprocess(monkeypatch):
    seen = {}

    class P:
        returncode, stdout, stderr = 0, "ok", ""

    def fake_run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return P()

    monkeypatch.setattr(drift_pr.subprocess, "run", fake_run)
    res = drift_pr.subprocess_runner(["gh", "--version"], "/x")
    assert res.stdout == "ok" and seen["cmd"] == ["gh", "--version"]
    assert seen["kw"]["cwd"] == "/x" and "shell" not in seen["kw"]


def test_helper_source_has_no_merge_or_shell():
    src = (REPO / "scripts" / "drift_pr.py").read_text()
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    code = re.sub(r'"""[\s\S]*?"""', "", code)
    for bad in ('"merge"', "--auto", "shell=True", "os.system"):
        assert bad not in code, bad
    # "approve" appears only inside the GitHub setting's name and its error text
    # (the fallback issue quotes them); never as a gh argument or subcommand.
    for bad in ('"approve"', '"--approve"', '"review"'):
        assert bad not in code, bad
    rest = code.replace("create or approve pull requests", "").replace(
        "create and approve pull requests", "")
    assert "approve" not in rest


# ── workflow file ────────────────────────────────────────────────────────────

WF = REPO / ".github" / "workflows" / "price-drift.yml"


def _load_workflow():
    text = WF.read_text()
    try:
        import yaml
    except ImportError:  # CI installs no PyYAML; fall back to text checks
        return text, None
    return text, yaml.safe_load(text)


def test_workflow_schedule_permissions_and_steps():
    text, wf = _load_workflow()
    cron = re.search(r'cron:\s*"([^"]+)"', text).group(1)
    minute, hour, dom, mon, dow = cron.split()
    assert minute not in ("0", "00", "*") and minute.isdigit()
    assert (dom, mon, dow) == ("*", "*", "*")  # daily
    assert "workflow_dispatch" in text
    assert "GH_TOKEN: ${{ github.token }}" in text
    assert re.search(r"python scripts/drift_check\.py[\s\\]+--json-out", text)
    assert "--md-out" in text and "--write-proposal" in text
    assert "python scripts/drift_pr.py" in text
    assert "|| code=$?" in text  # exit 10 does not fail the step
    uses = re.findall(r"uses:\s*(\S+)", text)
    assert uses and set(uses) <= {"actions/checkout@v7", "actions/setup-python@v7"}
    assert not re.search(r"gh pr (merge|review)|--auto\b", text)

    if wf is not None:
        on = wf.get("on", wf.get(True))  # PyYAML parses bare `on` as True
        assert on["schedule"][0]["cron"] == cron
        assert "workflow_dispatch" in on
        assert wf["permissions"] == {"contents": "write", "pull-requests": "write", "issues": "write"}
        assert wf["concurrency"]["group"] and wf["concurrency"]["cancel-in-progress"] is False
        steps = wf["jobs"]["drift"]["steps"]
        assert any(s.get("with", {}).get("python-version") == "3.12" for s in steps)
        runs = [s.get("run", "") for s in steps]
        assert any("pip install -r requirements.txt" in r for r in runs)
        pr_step = next(s for s in steps if "drift_pr.py" in s.get("run", ""))
        assert pr_step["env"]["GH_TOKEN"] == "${{ github.token }}"
    else:
        assert re.search(r"^permissions:\n  contents: write\s*(#.*)?\n  pull-requests: write\s*(#.*)?\n"
                         r"  issues: write", text, re.M)
        assert re.search(r"^concurrency:\n  group: \S+", text, re.M)
        assert 'python-version: "3.12"' in text


def test_workflow_has_no_untrusted_expression_in_run():
    text = WF.read_text()
    # Every ${{ }} used by a shell must come through env:, not inline in run:.
    in_run = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("run:"):
            in_run = True
            indent = len(line) - len(line.lstrip())
            continue
        if in_run and stripped and (len(line) - len(line.lstrip())) <= indent:
            in_run = False
        if in_run:
            assert "${{" not in line, line


def test_workflow_base_branch_falls_back_to_ref_name():
    # default_branch can be empty on `schedule` events; scheduled runs are on the
    # default branch, so github.ref_name is right there.
    text, wf = _load_workflow()
    expr = "${{ github.event.repository.default_branch || github.ref_name }}"
    assert f"ref: {expr}" in text
    assert f"BASE_BRANCH: {expr}" in text
    assert text.count("github.event.repository.default_branch") == 2  # no bare use left
    if wf is not None:
        steps = wf["jobs"]["drift"]["steps"]
        checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout"))
        assert checkout["with"]["ref"] == expr
        pr_step = next(s for s in steps if "drift_pr.py" in s.get("run", ""))
        assert pr_step["env"]["BASE_BRANCH"] == expr


def test_workflow_checkout_does_not_persist_credentials():
    text, wf = _load_workflow()
    assert re.search(r"^\s+persist-credentials: false\s*$", text, re.M)
    # Full history, so origin/<base>..origin/automation/price-drift lists only the
    # branch's own commits (a shallow base would make every ancestor look new).
    assert re.search(r"^\s+fetch-depth: 0\s*$", text, re.M)
    if wf is not None:
        steps = wf["jobs"]["drift"]["steps"]
        checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout"))
        assert checkout["with"]["persist-credentials"] is False
        assert checkout["with"]["fetch-depth"] == 0
    # The token reaches git only through gh's credential helper, never a URL or echo.
    assert "x-access-token" not in text and not re.search(r"echo[^\n]*TOKEN", text)


def test_exit_2_expiry_failure_is_reported_and_still_fails(env, capsys):
    class Failing(FakeRunner):
        def __call__(self, cmd, cwd=None):
            res = super().__call__(cmd, cwd)
            return drift_pr.Result(1, "", "gh down") if cmd[:3] == ["gh", "issue", "create"] else res
    assert env(2, Failing(), expiry_warning=True) == 1
    assert "gh down" in capsys.readouterr().out


def test_empty_base_branch_falls_back_to_gh(env):
    # BASE_BRANCH can still be empty if both expressions are; gh is the last fallback.
    env(10, FakeRunner())
    out = env.repo.parent / "out"
    r = FakeRunner()
    assert drift_pr.main(["--exit-code", "10", "--json", str(out / "drift.json"),
                          "--md", str(out / "drift.md"), "--proposal", str(env.proposal),
                          "--repo-dir", str(env.repo), "--base", ""], runner=r) == 0
    assert r.find("gh", "repo", "view")
    assert ["git", "checkout", "-B", "automation/price-drift", "origin/main"] in r.calls


# ── PR step fails: fallback issue, expiry always runs (production fix 2026-12-08) ──

PERM_ERR = ("pull request create failed: GraphQL: GitHub Actions is not permitted to create "
            "or approve pull requests (createPullRequest)\n")


def _issue_creates(r, label):
    return [c for c in r.find("gh", "issue", "create") if c[c.index("--label") + 1] == label]


def _fallback_issue(fp, number=5):
    return {"number": number, "title": drift_pr.FALLBACK_TITLE, "url": f"https://x/issues/{number}",
            "body": f"{drift_pr.FALLBACK_MARKER}\nnote\n\n<!-- sc7-fingerprint: {fp} -->\n"}


def test_pr_permission_failure_opens_fallback_issue_and_still_handles_expiry(env, capsys):
    r = FakeRunner(pr_error=PERM_ERR, labels=["price-drift", "needs-human-verification"])
    assert env(10, r, expiry_warning=True) == 1          # the job stays red
    assert len(r.find("gh", "pr", "create")) == 1
    assert len(r.find("git", "push")) == 1               # the proposal was pushed first
    fallback = _issue_creates(r, "price-drift")
    assert len(fallback) == 1
    c = fallback[0]
    assert c[c.index("--title") + 1] == drift_pr.FALLBACK_TITLE
    assert "--body-file" in c and "--body" not in c
    body = r.files[r.calls.index(c)]
    assert drift_pr.FALLBACK_MARKER in body
    assert "Settings → Actions → General → Workflow permissions" in body
    assert "Allow GitHub Actions to create and approve pull requests" in body
    assert "`automation/price-drift`" in body
    assert "## Price drift" in body and "`$(rm -rf /)` \"quoted\"" in body   # the drift Markdown
    assert drift_pr.fingerprint_in(body) == FP_NEW
    assert body.index("Allow GitHub Actions") < body.index("## Price drift")  # note on top
    assert "unknown" not in body.lower()
    # Expiry handling still ran after the PR step failed.
    expiry = _issue_creates(r, "price-expiry")
    assert len(expiry) == 1
    assert r.calls.index(fallback[0]) < r.calls.index(expiry[0])
    out = capsys.readouterr().out
    assert "::error::" in out and "not permitted" in out
    _no_merge(r)


def test_pr_permission_failure_same_fingerprint_is_not_duplicated(env):
    r = FakeRunner(pr_error=PERM_ERR, drift_issues=[_fallback_issue(FP_NEW)])
    assert env(10, r) == 1
    assert r.find("gh", "issue", "create") == []
    assert r.find("gh", "issue", "edit") == []
    assert r.find("gh", "issue", "close") == []


def test_pr_permission_failure_new_fingerprint_edits_the_issue(env):
    r = FakeRunner(pr_error=PERM_ERR, drift_issues=[_fallback_issue(FP_OLD)])
    assert env(10, r) == 1
    assert r.find("gh", "issue", "create") == []
    edits = r.find("gh", "issue", "edit")
    assert len(edits) == 1 and edits[0][3] == "5" and "--body-file" in edits[0]
    body = r.files[r.calls.index(edits[0])]
    assert drift_pr.fingerprint_in(body) == FP_NEW and drift_pr.FALLBACK_MARKER in body


def test_pr_edit_failure_also_falls_back(env):
    r = FakeRunner(pr_error=PERM_ERR,
                   prs=[{"number": 7, "url": "u", "body": f"<!-- sc7-fingerprint: {FP_OLD} -->"}])
    assert env(10, r) == 1
    assert len(r.find("gh", "pr", "edit")) == 1
    assert len(_issue_creates(r, "price-drift")) == 1


def test_later_successful_pr_closes_the_fallback_issue(env):
    r = FakeRunner(drift_issues=[_fallback_issue(FP_OLD)],
                   labels=["price-drift", "needs-human-verification"])
    assert env(10, r) == 0
    closes = r.find("gh", "issue", "close")
    assert len(closes) == 1 and closes[0][3] == "5" and "--comment" in closes[0]
    assert "https://github.com/o/r/pull/12" in closes[0][closes[0].index("--comment") + 1]
    assert r.find("gh", "issue", "create") == [] and r.find("gh", "issue", "edit") == []
    _no_merge(r)


def test_successful_pr_edit_closes_the_fallback_issue_with_its_url(env):
    r = FakeRunner(drift_issues=[_fallback_issue(FP_OLD)],
                   prs=[{"number": 7, "url": "https://x/pull/7",
                         "body": f"<!-- sc7-fingerprint: {FP_OLD} -->"}])
    assert env(10, r) == 0
    closes = r.find("gh", "issue", "close")
    assert len(closes) == 1 and "https://x/pull/7" in closes[0][closes[0].index("--comment") + 1]


def test_successful_pr_leaves_unrelated_price_drift_issues_alone(env):
    other = {"number": 9, "title": "human note", "body": "about drift", "url": "u"}
    r = FakeRunner(drift_issues=[other])
    assert env(10, r) == 0
    assert r.find("gh", "issue", "close") == []


def test_unknown_pr_failure_opens_fallback_issue_with_first_line_and_no_token(env, capsys):
    err = ("HTTP 502: bad gateway (token ghs_ABCDEF1234567890abcdef github_pat_11AAAA_bbbb)\n"
           "second line with details\n")
    r = FakeRunner(pr_error=err)
    assert env(10, r, expiry_warning=True) == 1
    fallback = _issue_creates(r, "price-drift")
    assert len(fallback) == 1
    body = r.files[r.calls.index(fallback[0])]
    assert "unknown" in body.lower()
    assert "HTTP 502: bad gateway" in body
    assert "second line" not in body
    assert "ghs_ABCDEF" not in body and "github_pat_11" not in body
    assert "`automation/price-drift`" in body
    assert drift_pr.fingerprint_in(body) == FP_NEW
    assert not any("ghs_ABCDEF" in a for c in r.calls for a in c)
    assert len(_issue_creates(r, "price-expiry")) == 1
    assert "ghs_ABCDEF" not in capsys.readouterr().out


def test_fallback_issue_failure_still_runs_expiry(env):
    class Failing(FakeRunner):
        def __call__(self, cmd, cwd=None):
            res = super().__call__(cmd, cwd)
            if cmd[:3] == ["gh", "issue", "create"] and "price-drift" in cmd:
                return drift_pr.Result(1, "", "issues down")
            return res
    r = Failing(pr_error=PERM_ERR)
    assert env(10, r, expiry_warning=True) == 1
    assert len(_issue_creates(r, "price-expiry")) == 1


@pytest.mark.parametrize("failure", ["push", "fingerprint", "pr_permission", "pr_unknown"])
def test_expiry_runs_when_the_drift_step_fails(env, failure):
    class Failing(FakeRunner):
        def __call__(self, cmd, cwd=None):
            res = super().__call__(cmd, cwd)
            if failure == "push" and cmd[:2] == ["git", "push"]:
                return drift_pr.Result(1, "", "rejected")
            return res
    pr_error = {"pr_permission": PERM_ERR, "pr_unknown": "boom"}.get(failure)
    r = Failing(pr_error=pr_error)
    fp = "" if failure == "fingerprint" else FP_NEW
    assert env(10, r, expiry_warning=True, fingerprint=fp) == 1
    assert len(_issue_creates(r, "price-expiry")) == 1
    if failure == "push":
        assert r.find("gh", "pr", "create") == [] and _issue_creates(r, "price-drift") == []


def test_expiry_runs_even_on_an_unexpected_exception(env):
    env.proposal.write_text("{not json")
    r = FakeRunner()
    with pytest.raises(ValueError):
        env(10, r, expiry_warning=True)
    assert len(_issue_creates(r, "price-expiry")) == 1


@pytest.mark.parametrize("code", [0, 10])
def test_expiry_failure_after_a_good_drift_step_fails_the_job(env, code, capsys):
    class Failing(FakeRunner):
        def __call__(self, cmd, cwd=None):
            res = super().__call__(cmd, cwd)
            return drift_pr.Result(1, "", "gh down") if cmd[:3] == ["gh", "issue", "create"] else res
    r = Failing()
    assert env(code, r, expiry_warning=True) == 1
    assert "expiry handling failed" in capsys.readouterr().out


@pytest.mark.parametrize("code", [0, 2, 10])
def test_expiry_runs_on_every_handled_exit_code(env, code):
    r = FakeRunner()
    expected = 1 if code == 2 else 0
    assert env(code, r, expiry_warning=True) == expected
    assert len(_issue_creates(r, "price-expiry")) == 1


def test_workflow_comment_mentions_the_fallback_issue():
    text = WF.read_text()
    assert "fallback issue" in text.lower() and "expiry" in text.lower()
