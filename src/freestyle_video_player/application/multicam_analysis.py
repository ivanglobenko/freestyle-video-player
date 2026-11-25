"""Camera analysis uses the shared SQL owner without changing open-file tokens."""

from collections import deque
from copy import deepcopy
import multiprocessing as mp
import time
from uuid import uuid4

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.domain.multicam import seconds
from freestyle_video_player.domain.processing import analysis_config
from freestyle_video_player.workers.processing import processing_main


class MulticamAnalysis:
    def __init__(self, external):
        self.external = external
        self.worker = self.active = self.project = None
        self.pause = mp.get_context('spawn').Event()
        self.requests, self.queue = {}, deque()
        self.runs, self.configs = [[], []], [[], []]
        self.epoch = 0
        self.model = None
        self.model_path = self.message = ''
        self.closing = False
        self.close_started = None
        self.invalid = set()

    @property
    def busy(self):
        return bool(self.active or self.queue or self.requests)

    def request(self, purpose, operation, *args, context=None):
        token = self.external(operation, *args)
        self.requests[token] = context or (purpose, self.epoch, None, None)
        return token

    def load(self, project):
        self.cancel()
        self.project = deepcopy(project)
        self.invalid.clear()
        self.runs = [[None] * len(track['parts']) for track in project['tracks']]
        self.configs = [[analysis_config({}) for _ in track['parts']] for track in project['tracks']]
        for camera in range(len(project['tracks'])):
            self.request('load', 'multicam_activity', project['id'], camera,
                         context=('load', self.epoch, camera, None))

    def analyze(self, camera, config, start, model_path):
        if self.busy or self.closing:
            raise ValueError(tr('Завершите или отмените текущую обработку'))
        if not model_path:
            raise ValueError(tr('Выберите модель через «Автопропуск → Выбрать модель…»'))
        self.epoch += 1
        self.message = ''
        self.model_path = model_path
        self.invalid.discard(camera)
        self.queue.append({'op': 'model', 'id': uuid4().hex, 'path': model_path, 'epoch': self.epoch})
        for index, part in enumerate(self.project['tracks'][camera]['parts']):
            begin, duration = float(seconds(part['start'])), float(seconds(part['duration']))
            if begin + duration > start:
                # Requested coverage must come from the requested settings;
                # an older ROI/model remains on disk until the new run commits.
                self.runs[camera][index] = None
                self.queue.append({'op': 'prepare', 'camera': camera, 'part': index,
                    'config': config, 'start': max(0., start - begin), 'epoch': self.epoch})

    def cancel(self):
        self.epoch += 1
        self.queue.clear()
        if self.worker and self.active:
            self.worker.cancel.set()

    def consume(self, event):
        if event.get('kind') != 'repository' or event.get('id') not in self.requests:
            return False
        purpose, epoch, camera, part = self.requests.pop(event['id'])
        current = epoch == self.epoch and not self.closing
        if 'error' in event:
            if current:
                self.message = event['error']
                if event.get('error_type') == 'SourceChanged' and camera is not None:
                    self.runs[camera] = [None] * len(self.runs[camera])
                    self.invalid.add(camera)
                self.cancel()
            return True
        value = event['result']
        if purpose == 'prepare':
            if not current:
                self.request('end', 'end_analysis', value['id'], 'cancelled')
            else:
                self.runs[camera][part] = value
                self.configs[camera][part] = value['config']
                if not value['cache_hit']:
                    self.start_worker({'op': 'analyze', 'id': value['id'], 'source': value['source'],
                        'config': value['config'], 'start': value['start'], 'model_path': self.model_path,
                        'model_sha256': value['model_sha256'], 'camera': camera, 'part': part, 'epoch': epoch})
        elif current and purpose == 'load':
            self.runs[camera] = [item['run'] for item in value]
            self.configs[camera] = [item['config'] for item in value]
        elif current and purpose in ('chunk', 'end') and camera is not None:
            self.runs[camera][part] = value
        return True

    def start_worker(self, task):
        self.active = task
        try:
            if self.worker is None or self.worker.reported_dead:
                if self.worker:
                    self.worker.close()
                self.worker = WorkerService(processing_main, {'pause': self.pause})
            self.worker.cancel.clear()
            self.worker.request(task)
        except (RuntimeError, OSError, ValueError) as error:
            self.fail(task, str(error))

    def fail(self, task, message, cancelled=False):
        self.active = None
        if task['op'] == 'analyze':
            self.request('end', 'end_analysis', task['id'], 'cancelled' if cancelled else 'error', message,
                context=('end', task['epoch'], task['camera'], task['part']))
        if not cancelled and task['epoch'] == self.epoch:
            self.message = message
            self.queue.clear()

    def poll(self, suspended=False):
        self.pause.set() if suspended else self.pause.clear()
        if self.worker:
            for event in self.worker.poll():
                task = self.active
                if task is None:
                    continue
                if event['kind'] == 'worker_error':
                    self.fail(task, event['message'])
                    continue
                if event.get('id') != task['id']:
                    continue
                if event['kind'] == 'model':
                    self.model, self.active = event['result'], None
                elif event['kind'] == 'analysis_chunk':
                    self.request('chunk', 'analysis_chunk', task['id'], event['samples'], event['covered_until'], event['state'],
                        context=('chunk', task['epoch'], task['camera'], task['part']))
                elif event['kind'] == 'processing_done':
                    self.active = None
                elif event['kind'] == 'processing_error':
                    if event.get('error_type') == 'SourceChanged' and task['op'] == 'analyze' and task['epoch'] == self.epoch:
                        self.invalid.add(task['camera'])
                        self.runs[task['camera']] = [None] * len(self.runs[task['camera']])
                    self.fail(task, event.get('message', ''), event.get('cancelled', False))
        if self.closing and self.active and time.monotonic() - self.close_started > 8:
            task = self.active
            self.worker.close()
            self.worker = None
            self.fail(task, str(tr('Обработка прервана при закрытии; проверьте staging')), True)
        if not self.busy and not self.closing:
            return
        if self.active is None and not self.requests and self.queue and not self.closing:
            task = self.queue.popleft()
            if task['op'] == 'prepare':
                self.request('prepare', 'start_multicam_analysis', self.project['id'], task['camera'], task['part'],
                    task['config'], self.model['sha256'], task['start'],
                    context=('prepare', task['epoch'], task['camera'], task['part']))
            else:
                self.start_worker(task)

    def shutdown(self):
        if not self.closing:
            self.closing, self.close_started = True, time.monotonic()
            self.cancel()
        return not self.busy

    def close(self):
        if self.worker:
            self.worker.close()
            self.worker = None
