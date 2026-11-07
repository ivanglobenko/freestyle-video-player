import base64
import json
from urllib.error import HTTPError

from publish_ci_report import collect, publish


def test_failed_build_report_keeps_the_failed_step_and_artifact_links():
    class Client:
        def request(self, path):
            return {"html_url": "https://github.com/owner/player/actions/runs/42"}

        def entries(self, path, key):
            if key == "jobs":
                return [{"id": 7, "name": "Windows", "status": "completed", "conclusion": "failure",
                         "steps": [{"name": "Build installer", "conclusion": "failure"}]}]
            return [{"id": 8, "name": "build-failure-windows-x64", "size_in_bytes": 128, "expired": False}]

        def failure_log(self, job_id):
            assert job_id == 7
            return "Missing native DLL"

    report = collect(Client(), {"run_id": 42, "attempt": 1}, "finished",
                     {"tests": {"result": "success"}, "models": {"result": "success"},
                      "installers": {"result": "failure"}})
    assert report["build_conclusion"] == "failure"
    assert report["jobs"][0]["steps"][0]["conclusion"] == "failure"
    assert report["jobs"][0]["log_tail"] == "Missing native DLL"
    assert report["artifacts"][0]["url"].endswith("/runs/42/artifacts/8")


class Repository:
    def __init__(self, latest, conflict=False):
        self.latest, self.conflict = latest, conflict
        self.calls, self.trees = [], []
        self.parent = "old-head"

    def request(self, path, payload=None, method=None):
        self.calls.append((path, payload, method))
        if path == "/git/ref/heads/build-results":
            return {"object": {"sha": self.parent}}
        if path.startswith("/git/commits/"):
            return {"tree": {"sha": "report-tree"}}
        if path.startswith("/contents/latest.json?"):
            return {"content": base64.b64encode(json.dumps(self.latest).encode()).decode()}
        if path == "/git/trees":
            self.trees.append(payload)
            return {"sha": "new-tree"}
        if path == "/git/commits":
            assert payload["parents"] == [self.parent]
            return {"sha": "new-commit"}
        if path == "/git/refs/heads/build-results":
            assert method == "PATCH" and payload["force"] is False
            if self.conflict:
                self.conflict = False
                self.parent = "concurrent-head"
                raise HTTPError("https://api.github.com/report", 422, "Reference changed", {}, None)
            return {}
        raise AssertionError(path)


def test_older_run_is_archived_without_replacing_the_latest_report():
    client = Repository({"run_id": 43, "attempt": 1})
    publish(client, {"run_id": 42, "attempt": 1, "phase": "finished"})
    assert [item["path"] for item in client.trees[0]["tree"]] == ["runs/42-1.json"]
    assert client.trees[0]["base_tree"] == "report-tree"
    assert not any("main" in path or "build/offline" in path for path, _, _ in client.calls)


def test_concurrent_report_update_retries_against_the_new_parent_without_force():
    client = Repository({"run_id": 41, "attempt": 1}, conflict=True)
    assert publish(client, {"run_id": 42, "attempt": 1, "phase": "finished"}) == "new-commit"
    assert len(client.trees) == 2
    assert {item["path"] for item in client.trees[-1]["tree"]} == {"latest.json", "runs/42-1.json"}
