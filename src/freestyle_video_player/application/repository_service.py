"""One repository thread/connection; UI requests are bounded and asynchronous."""

from freestyle_video_player.application.i18n import tr

from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue
from uuid import uuid4


class RepositoryService:
    def __init__(self, root):
        self.root = root
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fvp-repository")
        self.results = SimpleQueue()
        self.pending = {}
        self.futures = {}
        self.library = None
        self._closing = False
        self.closed = False
        self.submit("startup")

    def _call(self, operation, args, kwargs):
        if self.library is None:
            from freestyle_video_player.adapters.library import Library
            self.library = Library(self.root)
        return getattr(self.library, operation)(*args, **kwargs)

    def submit(self, operation, *args, context=None, **kwargs):
        if self._closing or self.closed:
            raise RuntimeError(tr("Библиотека закрывается"))
        if len(self.pending) >= 128:
            raise RuntimeError(tr("Очередь сохранения заполнена. Дождитесь подтверждения"))
        request_id = uuid4().hex
        self.pending[request_id] = (operation, context)
        future = self.executor.submit(self._call, operation, args, kwargs)
        self.futures[request_id] = future
        future.add_done_callback(lambda done, token=request_id: self.results.put((token, done)))
        return request_id

    def poll(self):
        result = []
        while not self.results.empty():
            request_id, future = self.results.get()
            operation, context = self.pending.pop(request_id)
            self.futures.pop(request_id, None)
            try:
                value = future.result()
                result.append({"id": request_id, "operation": operation, "context": context, "result": value})
            except Exception as error:
                result.append({"id": request_id, "operation": operation, "context": context,
                               "error": str(error), "error_type": type(error).__name__})
        return result

    def close_async(self, checkpoint=None):
        if self._closing or self.closed:
            return
        self._closing = True
        critical = {"mark_in", "cancel_draft", "create_clip", "trim_clip", "undo", "save_shortcuts", "checkpoint",
                    "prepare_note", "finish_note", "fail_note", "edit_note", "save_voice_settings", "save_playlist", "import_dictionary", "save_dictionary",
                    "save_athlete_names", "edit_athlete_names",
                    "save_note_settings", "save_onboarding", "save_processing_settings", "save_analysis_config", "prepare_export", "export_result", "analysis_chunk", "end_analysis"}
        critical.update({"save_multicam_project", "save_multicam_state", "create_multicam_cut", "delete_multicam_cut", "retime_multicam_cut", "prepare_multicam_export", "start_multicam_analysis"})
        critical.update({'prepare_all_export', 'prepare_all_multicam_export'})
        critical.update({'commit_export_paths', 'undo_multicam_action', 'open_review_queue', 'select_review_project', 'relink_review_source', 'save_training_details', 'set_clip_mark'})
        before_close = [self.futures[key] for key, value in self.pending.items() if value[0] in critical]

        def finish():
            for pending in before_close:
                if pending.exception() is not None:
                    raise RuntimeError(tr("Не все изменения сохранены. Проверьте ошибку и повторите действие перед закрытием."))
            if self.library:
                if checkpoint:
                    self.library.checkpoint(**checkpoint, clean=True)
                self.library.close()
            return True

        request_id = uuid4().hex
        self.pending[request_id] = ("close", None)
        future = self.executor.submit(finish)
        future.add_done_callback(lambda done: self.results.put((request_id, done)))

    def finish_close(self, succeeded):
        if succeeded:
            self.closed = True
            self.executor.shutdown(wait=False)
        else:
            self._closing = False
