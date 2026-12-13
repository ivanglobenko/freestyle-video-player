"""List Actions artifacts and caches (read-only) and publish the list to a report branch."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import publish_ci_report as reports


def main():
    client = reports.GitHub(os.environ['GITHUB_REPOSITORY'], os.environ['GH_TOKEN'])
    artifacts = client.entries('/actions/artifacts', 'artifacts')
    caches = client.request('/actions/cache/usage')
    result = {
        'repository': client.repository, 'run_id': int(os.environ['GITHUB_RUN_ID']),
        'attempt': int(os.environ['GITHUB_RUN_ATTEMPT']), 'phase': 'artifact-inventory',
        'artifact_count': len(artifacts),
        'artifact_bytes_live': sum(a['size_in_bytes'] for a in artifacts if not a['expired']),
        'cache_usage': caches,
        'artifacts': [{key: item.get(key) for key in ('id', 'name', 'size_in_bytes', 'created_at', 'expires_at', 'expired')}
                      | {'workflow_run': {'id': item['workflow_run']['id'], 'head_branch': item['workflow_run'].get('head_branch')}}
                      for item in artifacts],
    }
    reports.REPORT_BRANCH = 'artifact-cleanup-results'
    reports.publish(client, result)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
