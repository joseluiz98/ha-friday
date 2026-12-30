import pytest
from friday_server_agent.ota import github as g

def fake(responses, calls):
    def fetch(url):
        calls.append(url)
        v = responses[url]
        if isinstance(v, Exception):
            raise v
        return v
    return fetch

BASE = "https://api.github.com/repos/o/r"
def rel(tag, draft=False):
    return {"tag_name": tag, "draft": draft, "published_at": "2026-11-10T12:00:00Z", "body": "notes", "html_url": "u"}
def runs_url(sha):
    return f"{BASE}/actions/runs?head_sha={sha}&event=push&per_page=100"
def run(path, tag, status="completed", conclusion="success", event="push", id=1):
    return {"id": id, "path": path, "head_branch": tag, "status": status, "conclusion": conclusion, "event": event}
def runs(tag, *pairs):
    """The two test workflows of `tag`: one pair (status, conclusion) for each; a missing second one passed."""
    if not pairs:
        return {"workflow_runs": []}
    pairs = [*pairs, ("completed", "success")][:2]
    return {"workflow_runs": [run(p, tag, *pair) for p, pair in zip(g.TEST_WORKFLOWS, pairs)]}

def test_green_red_pending_and_drafts():
    calls = []
    w = g.GitHubWatcher("o/r", fake({
        f"{BASE}/releases?per_page=30": [rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0"), rel("v9.9.9", draft=True)],
        f"{BASE}/commits/v0.3.0": {"sha": "a" * 40}, runs_url("a" * 40): runs("v0.3.0", ("completed", "success"), ("completed", "skipped")),
        f"{BASE}/commits/v0.4.0": {"sha": "b" * 40}, runs_url("b" * 40): runs("v0.4.0", ("completed", "failure")),
        f"{BASE}/commits/v0.5.0": {"sha": "c" * 40}, runs_url("c" * 40): runs("v0.5.0", ("in_progress", None)),
    }, calls))
    out = w.poll({})
    assert {t: i.release.ci for t, i in out.items()} == {"v0.3.0": "green", "v0.4.0": "red", "v0.5.0": "pending"}
    assert out["v0.3.0"].release.sha == "a" * 40 and out["v0.3.0"].release.published_at == 1794312000.0

def test_pending_ci_is_not_eligible():
    from friday_agent_core.ota import channels as c
    w = g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": [rel("v0.5.0")],
        f"{BASE}/commits/v0.5.0": {"sha": "c" * 40}, runs_url("c" * 40): runs("v0.5.0")}, []))
    assert c.eligible([i.release for i in w.poll({}).values()]) == []  # no runs yet = pending

def test_final_ci_not_refetched_and_deleted_release_disappears():
    calls = []
    first = g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": [rel("v0.3.0")],
        f"{BASE}/commits/v0.3.0": {"sha": "a" * 40}, runs_url("a" * 40): runs("v0.3.0", ("completed", "success"))}, [])).poll({})
    w = g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": [rel("v0.3.0")],
        f"{BASE}/commits/v0.3.0": {"sha": "a" * 40}}, calls))
    assert w.poll(first)["v0.3.0"].release.ci == "green"
    assert not any("/actions/runs" in u for u in calls)

def test_deleted_release_disappears():
    known = {"v0.3.0": g.ReleaseInfo(release=__import__("friday_agent_core.ota.channels", fromlist=["x"]).Release("v0.3.0", "a"*40, 0.0, "green"), notes="", url="")}
    w = g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": []}, []))
    assert w.poll(known) == {}

def test_network_error_raises():
    w = g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": OSError("down")}, []))
    with pytest.raises(g.GitHubError):
        w.poll({})

def _watcher(tag, sha, rs, calls, prerelease=False, now=1794312000.0 + 3600):
    r = rel(tag)
    r["prerelease"] = prerelease
    return g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": [r],
        f"{BASE}/commits/{tag}": {"sha": sha}, runs_url(sha): rs}, calls),
        clock=lambda: now)

def test_pending_is_requeried_next_poll():
    first = _watcher("v0.5.0", "c" * 40, runs("v0.5.0", ("in_progress", None)), []).poll({})
    assert first["v0.5.0"].release.ci == "pending"
    calls = []
    out = _watcher("v0.5.0", "c" * 40, runs("v0.5.0", ("completed", "success")), calls).poll(first)
    assert out["v0.5.0"].release.ci == "green" and any("/actions/runs" in u for u in calls)

@pytest.mark.parametrize("conclusion", ["cancelled", "timed_out", "stale", "action_required", None])
def test_cancelled_counts_as_pending(conclusion):
    out = _watcher("v0.5.0", "c" * 40, runs("v0.5.0", ("completed", conclusion)), []).poll({})
    assert out["v0.5.0"].release.ci == "pending"

def test_failure_beats_pending_and_unknown_is_red():
    assert _watcher("v1.0.0", "a" * 40, runs("v1.0.0", ("completed", "failure"), ("in_progress", None)), []).poll({})["v1.0.0"].release.ci == "red"
    assert _watcher("v1.0.0", "a" * 40, runs("v1.0.0", ("completed", "startup_failure")), []).poll({})["v1.0.0"].release.ci == "red"
    assert _watcher("v1.0.0", "a" * 40, runs("v1.0.0", ("completed", "weird")), []).poll({})["v1.0.0"].release.ci == "red"

def test_full_poll_notices_moved_tag_and_red_to_green():
    red = _watcher("v0.4.0", "b" * 40, runs("v0.4.0", ("completed", "failure")), []).poll({})
    assert red["v0.4.0"].release.ci == "red"
    calls = []
    w = _watcher("v0.4.0", "d" * 40, runs("v0.4.0", ("completed", "success")), calls)
    # FINDING 8 (16/11): a red CI is rechecked on every poll (a rerun turns it green); only green is final
    assert w.poll(red)["v0.4.0"].release.ci == "green"
    green = w.poll(red)
    calls.clear()
    w.poll(green)
    assert not any("/actions/runs" in u for u in calls)
    out = w.poll(red, full=True)["v0.4.0"].release
    assert out.ci == "green" and out.sha == "d" * 40

def test_prerelease_flag_propagates():
    out = _watcher("v0.6.0", "e" * 40, runs("v0.6.0", ("completed", "success")), [], prerelease=True).poll({})
    assert out["v0.6.0"].release.prerelease is True
    assert _watcher("v0.6.0", "e" * 40, runs("v0.6.0", ("completed", "success")), []).poll({})["v0.6.0"].release.prerelease is False

def test_malformed_payload_raises():
    w = g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": [{"draft": False}]}, []))
    with pytest.raises(g.GitHubError):
        w.poll({})
    w = g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": [rel("v0.5.0")],
        f"{BASE}/commits/v0.5.0": {"nosha": 1}}, []))
    with pytest.raises(g.GitHubError):
        w.poll({})

def test_tag_is_url_quoted():
    calls = []
    w = g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": [rel("v1/x y")],
        f"{BASE}/commits/v1%2Fx%20y": {"sha": "a" * 40}, runs_url("a" * 40): runs("v1/x y")}, calls))
    assert w.poll({})["v1/x y"].release.ci == "pending"


def test_an_old_red_stays_final_on_normal_polls():
    red = _watcher("v0.4.0", "b" * 40, runs("v0.4.0", ("completed", "failure")), []).poll({})
    calls = []
    w = _watcher("v0.4.0", "d" * 40, runs("v0.4.0", ("completed", "success")), calls, now=1794312000.0 + 3 * 86400)
    assert w.poll(red)["v0.4.0"].release.ci == "red"
    assert not any("/actions/runs" in u for u in calls)


# ---- GitHubPublisher (marks a soaked pre-release as the stable release)
def _publisher(tmp_path, token="s3cret-token\n", responses=None, calls=None):
    tf = tmp_path / "github_token"
    if token is not None:
        tf.write_text(token)
    calls = calls if calls is not None else []

    def request(method, url, headers, body):
        calls.append((method, url, dict(headers), body))
        v = (responses or {}).get((method, url), {"id": 77})
        if isinstance(v, Exception):
            raise v
        return v
    return g.GitHubPublisher("o/r", str(tf), request=request), calls


def test_promote_patches_the_release_by_tag(tmp_path):
    pub, calls = _publisher(tmp_path)
    pub.promote("v0.3.7")
    assert [(m, u) for m, u, _, _ in calls] == [("GET", f"{BASE}/releases/tags/v0.3.7"),
                                                ("PATCH", f"{BASE}/releases/77")]
    for _, _, headers, _ in calls:
        assert headers["Authorization"] == "Bearer s3cret-token"
        assert headers["Accept"] == "application/vnd.github+json"
        assert headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert calls[1][3] == {"prerelease": False, "make_latest": "true"}


def test_promote_without_token_raises_no_token(tmp_path):
    pub, calls = _publisher(tmp_path, token=None)
    with pytest.raises(g.GitHubError, match="no_token"):
        pub.promote("v0.3.7")
    pub, calls = _publisher(tmp_path, token="  \n")
    with pytest.raises(g.GitHubError, match="no_token"):
        pub.promote("v0.3.7")
    assert calls == []


def test_promote_http_error_has_no_token_in_message(tmp_path):
    import urllib.error
    err = urllib.error.HTTPError(f"{BASE}/releases/77", 403, "forbidden", {}, None)
    pub, _ = _publisher(tmp_path, responses={("PATCH", f"{BASE}/releases/77"): err})
    with pytest.raises(g.GitHubError) as ei:
        pub.promote("v0.3.7")
    assert str(ei.value) == "http 403" and "s3cret" not in str(ei.value)
    pub, _ = _publisher(tmp_path, responses={("GET", f"{BASE}/releases/tags/v0.3.7"): OSError("s3cret-token")})
    with pytest.raises(g.GitHubError) as ei:
        pub.promote("v0.3.7")
    assert "s3cret" not in str(ei.value)


def test_publisher_check_for_the_boot_log(tmp_path):  # M8
    f = tmp_path / "github_token"
    p = g.GitHubPublisher("o/r", str(f))
    assert p.check() == "missing"
    f.write_text("\n")
    assert p.check() == "missing"
    f.write_text("github_pat_x\n")
    f.chmod(0o644)
    assert p.check() == "open_permissions"
    f.chmod(0o600)
    assert p.check() == "ok"


def test_token_added_after_boot_is_used_without_a_restart(tmp_path):  # M8
    f = tmp_path / "github_token"
    calls = []
    def request(method, url, headers, body):
        calls.append(method)
        return {"id": 7} if method == "GET" else {}
    p = g.GitHubPublisher("o/r", str(f), request=request)
    with pytest.raises(g.GitHubError, match="no_token"):
        p.promote("v0.3.7")
    f.write_text("github_pat_x")
    p.promote("v0.3.7")
    assert calls == ["GET", "PATCH"]


def test_agent_always_builds_the_publisher_and_logs_it():  # M8
    import pathlib
    src = (pathlib.Path(g.__file__).parents[1] / "__main__.py").read_text()
    assert "if os.path.exists(gh_token_file) else None" not in src
    assert "automatic promotion" in src and "publisher.check()" in src


def test_promotion_on_github_is_seen_without_refetching_ci():
    calls = []
    first = _watcher("v0.3.8", "a" * 40, runs("v0.3.8", ("completed", "success")), [], prerelease=True).poll({})
    assert first["v0.3.8"].release.prerelease is True
    r = rel("v0.3.8")
    r["prerelease"] = False
    w = g.GitHubWatcher("o/r", fake({f"{BASE}/releases?per_page=30": [r]}, calls))
    out = w.poll(first)["v0.3.8"]
    assert out.release.prerelease is False and out.release.ci == "green" and out.release.sha == "a" * 40
    assert calls == [f"{BASE}/releases?per_page=30"]


# ---- only the tests of the release count (30/12: a Dependabot job kept v0.6.0 from every device)
TESTS, VALIDATE = g.TEST_WORKFLOWS
SHA = "1" * 40


def _ci_of(*found, tag="v0.6.0"):
    return _watcher(tag, SHA, {"workflow_runs": list(found)}, []).poll({})[tag].release.ci


def _passed(tag="v0.6.0"):
    return [run(TESTS, tag), run(VALIDATE, tag)]


def test_a_failed_robot_job_on_the_commit_does_not_block_the_release():
    dependabot = run("dynamic/dependabot/dependabot-updates", "master", conclusion="failure", event="dynamic")
    assert _ci_of(dependabot, *_passed()) == "green"


@pytest.mark.parametrize("other", [
    run(TESTS, "master", conclusion="failure"),                          # the push of the branch
    run(VALIDATE, "v0.6.0", conclusion="failure", event="schedule"),     # the nightly check
    run(".github/workflows/other.yml", "v0.6.0", conclusion="failure"),  # not a test of the release
])
def test_only_the_tag_push_of_the_test_workflows_counts(other):
    assert _ci_of(other, *_passed()) == "green"
    assert _ci_of({**other, "conclusion": "success"}) == "pending"  # and it never makes a release green


@pytest.mark.parametrize("path", g.TEST_WORKFLOWS)
def test_each_test_workflow_can_block_and_a_missing_one_waits(path):
    rest = [r for r in _passed() if r["path"] != path]
    assert _ci_of(*rest) == "pending"
    assert _ci_of(run(path, "v0.6.0", conclusion="failure"), *rest) == "red"


def test_the_newest_run_of_a_workflow_wins():  # the tag was pushed again on the same commit
    old, new = run(TESTS, "v0.6.0", conclusion="failure", id=5), run(TESTS, "v0.6.0", id=9)
    for order in ([old, new], [new, old]):
        assert _ci_of(*order, run(VALIDATE, "v0.6.0")) == "green"
    assert _ci_of({**old, "id": 10}, new, run(VALIDATE, "v0.6.0")) == "red"


def test_failed_jobs_names_only_the_failed_ones():
    red = run(TESTS, "v0.6.0", conclusion="failure", id=7)
    jobs = {"jobs": [{"name": "python", "status": "completed", "conclusion": "failure"},
                     {"name": "sweep", "status": "completed", "conclusion": "success"}]}
    w = g.GitHubWatcher("o/r", fake({runs_url(SHA): {"workflow_runs": [red, run(VALIDATE, "v0.6.0")]},
                                     f"{BASE}/actions/runs/7/jobs?per_page=100": jobs}, []))
    assert w.failed_jobs(SHA, "v0.6.0") == ["python"]
    w = g.GitHubWatcher("o/r", fake({runs_url(SHA): {"workflow_runs": [{"id": 1}]}}, []))
    with pytest.raises(g.GitHubError):
        w.failed_jobs(SHA, "v0.6.0")


def test_the_test_workflows_exist_and_run_on_a_version_tag():
    """A renamed workflow, or one that no longer runs on tags, would keep every release waiting in silence."""
    import pathlib
    import yaml
    root = pathlib.Path(__file__).resolve().parents[2]
    for path in g.TEST_WORKFLOWS:
        on = yaml.safe_load((root / path).read_text())[True]  # YAML 1.1 reads the key `on` as true
        push = on["push"] or {}
        assert "push" in on and ("tags" not in push and "branches" not in push or "v*" in push.get("tags", [])), path


def test_a_full_poll_of_thirty_releases_stays_under_the_quota():
    """60 calls an hour with no token; the full poll of all 30 releases needed 61 and always failed."""
    tags = [f"v1.0.{n}" for n in range(30, 0, -1)]
    known = {t: g.ReleaseInfo(g.Release(t, "0" * 40, 1794312000.0, "red"), "", "") for t in tags}
    answers = {f"{BASE}/releases?per_page=30": [rel("v9.9.9", draft=True), *map(rel, tags)]}
    for n, t in enumerate(tags):
        sha = f"{n:040d}"
        answers |= {f"{BASE}/commits/{t}": {"sha": sha}, runs_url(sha): runs(t, ("completed", "success"))}
    calls = []
    out = g.GitHubWatcher("o/r", fake(answers, calls), clock=lambda: 1794312000.0 + 9 * 86400).poll(known, full=True)
    assert len(calls) == 1 + 2 * g.FULL_RECHECK <= 30  # two presses in one hour fit
    assert [t for t in tags if out[t].release.ci == "green"] == tags[:g.FULL_RECHECK] and len(out) == 30
