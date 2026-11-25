"""Save Actions status on an isolated Git branch readable with a deploy key.

Runs only inside Actions. The job token stays in memory; redirect downloads
receive no Authorization header. Never updates source branches or releases.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

REPORT_BRANCH = "build-results"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class GitHub:
    def __init__(self, repository, token):
        self.repository, self.token = repository, token
        self.base = "https://api.github.com/repos/" + repository

    def request(self, path, payload=None, method=None):
        request = Request(self.base + path,
                          data=json.dumps(payload).encode() if payload is not None else None,
                          headers={"Authorization": "Bearer " + self.token,
                                   "Accept": "application/vnd.github+json",
                                   "X-GitHub-Api-Version": "2022-11-28",
                                   "Content-Type": "application/json", "User-Agent": "FVP-build-report"},
                          method=method)
        with urlopen(request, timeout=30) as response:
            return json.load(response)

    def entries(self, path, key):
        values = []
        for page in range(1, 11):
            result = self.request(path + f"?per_page=100&page={page}")
            values.extend(result[key])
            if len(result[key]) < 100:
                return values
        raise RuntimeError("Unexpectedly large workflow response")

    def failure_log(self, job_id):
        request = Request(self.base + f"/actions/jobs/{job_id}/logs",
                          headers={"Authorization": "Bearer " + self.token, "User-Agent": "FVP-build-report"})
        try:
            response = build_opener(NoRedirect).open(request, timeout=30)
        except HTTPError as error:
            if error.code != 302:
                return "Log unavailable: HTTP " + str(error.code)
            location = error.headers["Location"]
            if urlsplit(location).scheme != "https":
                return "Log redirect requires HTTPS"
            # A temporary download URL is supplied by GitHub. Never send the
            # repository token to this download host or include the URL in Git.
            response = urlopen(Request(location, headers={"User-Agent": "FVP-build-report"}), timeout=30)
        with response:
            data = response.read(4 * 1024 * 1024)
        return data.decode("utf-8", errors="replace")[-24000:].replace(self.token, "[MASKED]")


def collect(client, context, phase, needs):
    run = client.request("/actions/runs/" + str(context["run_id"]))
    jobs = client.entries(f"/actions/runs/{context['run_id']}/jobs", "jobs")
    artifacts = client.entries(f"/actions/runs/{context['run_id']}/artifacts", "artifacts")
    outcomes = {name: needs.get(name, {}).get("result") for name in ("tests", "models", "installers")}
    result = {"schema_version": 1, **context, "phase": phase,
              "updated_at": datetime.now(timezone.utc).isoformat(), "run_url": run["html_url"],
              "build_conclusion": "in_progress" if phase == "started" else
                  "success" if outcomes["tests"] == "success" and all(value in ("success", "skipped") for value in outcomes.values()) else "failure",
              "job_results": outcomes, "jobs": [], "artifacts": []}
    for job in jobs:
        item = {key: job.get(key) for key in ("id", "name", "status", "conclusion", "html_url")}
        item["steps"] = [{key: step.get(key) for key in ("name", "status", "conclusion")}
                         for step in job.get("steps", [])]
        if job.get("conclusion") == "failure":
            try:
                item["log_tail"] = client.failure_log(job["id"])
            except (OSError, ValueError) as error:
                item["log_error"] = type(error).__name__
        result["jobs"].append(item)
    for artifact in artifacts:
        item = {key: artifact[key] for key in ("id", "name", "size_in_bytes", "expired")}
        item["url"] = run["html_url"] + "/artifacts/" + str(artifact["id"])
        result["artifacts"].append(item)
    return result


def publish(client, report):
    content = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    for _ in range(4):
        parent = base = None
        try:
            parent = client.request("/git/ref/heads/" + REPORT_BRANCH)["object"]["sha"]
        except HTTPError as error:
            if error.code != 404:
                raise
        if parent:
            base = client.request("/git/commits/" + parent)["tree"]["sha"]
        entries = [{"path": f"runs/{report['run_id']}-{report['attempt']}.json", "mode": "100644",
                    "type": "blob", "content": content}]
        latest = None
        if parent:
            try:
                import base64
                stored = client.request("/contents/latest.json?ref=" + parent)
                latest = json.loads(base64.b64decode(stored["content"]))
            except HTTPError as error:
                if error.code != 404:
                    raise
        if latest is None or (int(report["run_id"]), int(report["attempt"])) >= (int(latest["run_id"]), int(latest["attempt"])):
            entries.append({"path": "latest.json", "mode": "100644", "type": "blob", "content": content})
        tree = client.request("/git/trees", {"tree": entries, **({"base_tree": base} if base else {})})
        commit = client.request("/git/commits", {"message": f"ci: {report['phase']} run {report['run_id']}",
                                "tree": tree["sha"], "parents": [parent] if parent else []})
        try:
            if parent:
                client.request("/git/refs/heads/" + REPORT_BRANCH, {"sha": commit["sha"], "force": False}, "PATCH")
            else:
                client.request("/git/refs", {"ref": "refs/heads/" + REPORT_BRANCH, "sha": commit["sha"]})
            return commit["sha"]
        except HTTPError as error:
            if error.code not in (409, 422):
                raise
    raise RuntimeError("Report branch changed repeatedly; source branches were not modified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("started", "finished"), required=True)
    args = parser.parse_args()
    client = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GH_TOKEN"])
    context = {"repository": client.repository, "run_id": int(os.environ["GITHUB_RUN_ID"]),
               "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]), "source_sha": os.environ["GITHUB_SHA"]}
    report = collect(client, context, args.phase, json.loads(os.environ.get("BUILD_NEEDS", "{}")))
    commit = publish(client, report)
    print(json.dumps({"report_commit": commit, "run_url": report["run_url"], "build_conclusion": report["build_conclusion"]}))


if __name__ == "__main__":
    main()
