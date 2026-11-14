"""Delete only the nineteen artifact IDs explicitly approved by the owner."""
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import publish_ci_report as reports

def main():
    approved = json.loads(Path('.github/approved-artifact-cleanup-080.json').read_text())
    repository = os.environ['GITHUB_REPOSITORY']
    if repository != approved['repository']:
        raise RuntimeError('Repository does not match approval')
    client = reports.GitHub(repository, os.environ['GH_TOKEN'])
    keep = set(approved['preserve_artifact_ids'])
    targets = approved['delete_artifacts']
    if len(targets) != 19 or keep.intersection(item['id'] for item in targets):
        raise RuntimeError('Artifact scope does not match approval')
    result = {'repository': repository, 'run_id': int(os.environ['GITHUB_RUN_ID']),
              'attempt': int(os.environ['GITHUB_RUN_ATTEMPT']), 'phase': 'approved-artifact-cleanup',
              'deleted': [], 'already_absent': [], 'preserved': [], 'passed': False}
    reports.REPORT_BRANCH = 'artifact-cleanup-results'
    try:
        # Validate every extant target before the first deletion.
        present = []
        for item in targets:
            try:
                current = client.request('/actions/artifacts/' + str(item['id']))
            except HTTPError as error:
                if error.code != 404: raise
                result['already_absent'].append(item['id'])
                continue
            if any(current.get(key) != item.get(key) for key in ('id', 'name', 'created_at', 'size_in_bytes')):
                raise RuntimeError('Artifact identity changed: ' + str(item['id']))
            if current['workflow_run']['id'] != item['workflow_run']['id'] or current['workflow_run']['id'] == approved['preserve_run_id']:
                raise RuntimeError('Unexpected workflow run')
            present.append(item)
        for item in present:
            request = Request(client.base + '/actions/artifacts/' + str(item['id']),
                              headers={'Authorization': 'Bearer ' + client.token,
                                       'Accept': 'application/vnd.github+json', 'User-Agent': 'FVP-approved-cleanup'}, method='DELETE')
            with urlopen(request, timeout=30) as response:
                if response.status != 204: raise RuntimeError('Unexpected deletion response')
            result['deleted'].append(item['id'])
        remaining = {item['id'] for item in client.entries('/actions/artifacts', 'artifacts')}
        if remaining.intersection(item['id'] for item in targets):
            raise RuntimeError('A selected artifact remains')
        if not keep.issubset(remaining):
            raise RuntimeError('A preserved installer is missing')
        result['preserved'] = sorted(keep)
        result['passed'] = True
    except Exception as error:
        result['error'] = str(error).replace(client.token, '[MASKED]')
        raise
    finally:
        reports.publish(client, result)
        print(json.dumps(result))

if __name__ == '__main__':
    main()
