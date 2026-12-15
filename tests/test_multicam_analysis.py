from collections import deque
from itertools import count
from threading import Event

from test_multicam import real_project
from freestyle_video_player.application import multicam_analysis as module


class Worker:
    def __init__(self, target, initial):
        self.cancel, self.events = Event(), []
        self.tasks = []
        self.reported_dead = False
    def request(self, task):
        self.tasks.append(task)
        if task['op'] == 'model':
            self.events.append({'kind': 'model', 'id': task['id'], 'result': {'sha256': 'a' * 64}})
    def poll(self):
        result, self.events = self.events, []
        return result
    def close(self):
        self.cancel.set()


def coordinator(monkeypatch, library, authored_media, tmp_path):
    monkeypatch.setattr(module, 'WorkerService', Worker)
    repo = library[0]
    project = repo.save_multicam_project(real_project(authored_media, tmp_path))
    pending = deque()
    tokens = count()
    def external(operation, *args):
        token = str(next(tokens))
        pending.append((token, operation, args))
        return token
    manager = module.MulticamAnalysis(external)
    def drain():
        while pending:
            token, operation, args = pending.popleft()
            value = getattr(repo, operation)(*args)
            assert manager.consume({'kind': 'repository', 'id': token, 'result': value})
    manager.load(project)
    drain()
    manager.analyze(0, {'sample_hz': 4., 'before': 0., 'after': 0., 'merge_gap': 0.}, 0., '/model')
    manager.poll()  # Model request.
    manager.poll()  # Model receipt and first SQL preparation.
    return manager, repo, pending, drain


def test_cancel_before_sql_preparation_receipt_cannot_start_decoding(monkeypatch, library, authored_media, tmp_path):
    manager, repo, pending, drain = coordinator(monkeypatch, library, authored_media, tmp_path)
    assert pending[0][1] == 'start_multicam_analysis'
    manager.cancel()
    drain()
    manager.poll()
    assert not manager.busy
    assert [task['op'] for task in manager.worker.tasks] == ['model']
    rows = repo.connection.execute('SELECT state FROM activity_runs').fetchall()
    assert [row['state'] for row in rows] == ['cancelled']
    manager.close()


def test_all_parts_commit_sequentially_and_second_run_uses_the_cache(monkeypatch, library, authored_media, tmp_path):
    manager, repo, pending, drain = coordinator(monkeypatch, library, authored_media, tmp_path)
    for part in range(2):
        drain()
        task = manager.active
        assert task['op'] == 'analyze' and task['part'] == part
        manager.worker.events += [
            {'kind': 'analysis_chunk', 'id': task['id'], 'samples': [{'time': 0., 'score': .8}],
             'covered_until': .25, 'state': 'complete'},
            {'kind': 'processing_done', 'id': task['id']}]
        manager.poll()
        assert manager.active is None and manager.requests
        drain()
        manager.poll()
    assert not manager.busy and all(run['state'] == 'complete' for run in manager.runs[0])
    analyzed = len([task for task in manager.worker.tasks if task['op'] == 'analyze'])
    manager.analyze(0, manager.runs[0][0]['config'], 0., '/model')
    for _ in range(10):
        manager.poll()
        drain()
        if not manager.busy:
            break
    assert not manager.busy
    assert len([task for task in manager.worker.tasks if task['op'] == 'analyze']) == analyzed
    manager.close()


def test_shutdown_waits_for_durable_partial_coverage_and_cancellation_receipt(monkeypatch, library, authored_media, tmp_path):
    manager, repo, pending, drain = coordinator(monkeypatch, library, authored_media, tmp_path)
    drain()
    task = manager.active
    assert not manager.shutdown() and manager.worker.cancel.is_set()
    manager.worker.events += [
        {'kind': 'analysis_chunk', 'id': task['id'], 'samples': [{'time': 0., 'score': 0.}],
         'covered_until': .25, 'state': 'running'},
        {'kind': 'processing_error', 'id': task['id'], 'message': 'cancelled', 'cancelled': True}]
    manager.poll()
    assert not manager.shutdown()
    drain()
    assert manager.shutdown()
    saved = repo.analysis_view(task['id'])
    assert saved['state'] == 'cancelled' and saved['sample_count'] == 1
    assert saved['covered_until'] == .25
    manager.close()
