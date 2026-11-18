"""One cancellable CPU task at a time; voice has a shared pause event."""

from freestyle_video_player.application.i18n import tr

from freestyle_video_player.application.worker_service import receive, send


def processing_main(connection, cancel, initial):
    pause = initial.get("pause")
    detector, detector_path = None, None

    def checkpoint():
        while pause is not None and pause.is_set():
            if cancel.wait(0.05):
                raise InterruptedError(tr("Обработка отменена"))
        if cancel.is_set():
            raise InterruptedError(tr("Обработка отменена"))

    try:
        while True:
            message = receive(connection)
            op, task_id = message["op"], message.get("id")
            if op == "close":
                return
            try:
                checkpoint()
                if op == "model":
                    from freestyle_video_player.adapters.detection import validate_detector
                    result = validate_detector(message["path"], checkpoint)
                    if detector and detector.manifest["sha256"] != result["sha256"]:
                        detector, detector_path = None, None
                    send(connection, {"kind": "model", "id": task_id, "result": result})
                elif op == "export":
                    from freestyle_video_player.adapters.export import export_clip
                    result = export_clip(message["plan"], checkpoint,
                                         lambda phase, value: send(connection, {"kind": "processing_progress", "id": task_id,
                                                                               "phase": phase, "value": value}))
                    send(connection, {"kind": "processing_done", "id": task_id, "op": op, "result": result})
                elif op == 'organize_exports':
                    from freestyle_video_player.adapters.export_storage import organize_exports
                    result = organize_exports(message['root'], message['jobs'], checkpoint)
                    send(connection, {'kind': 'processing_done', 'id': task_id, 'op': op, 'result': result})
                elif op == "analyze":
                    from freestyle_video_player.adapters.detection import analyze, PresenceDetector
                    if detector is None or detector_path != message["model_path"]:
                        detector = PresenceDetector(message["model_path"])
                        detector_path = message["model_path"]
                    if detector.manifest["sha256"] != message["model_sha256"]:
                        raise ValueError(tr("Модель изменилась после запуска анализа; выберите её заново"))
                    analyze(message["source"], message["model_path"], message["config"], message["start"], checkpoint,
                            lambda samples, until, state: send(connection, {"kind": "analysis_chunk", "id": task_id,
                                                                          "samples": samples, "covered_until": until, "state": state}), detector)
                    send(connection, {"kind": "processing_done", "id": task_id, "op": op})
                else:
                    raise ValueError(tr("Неизвестное задание обработки"))
            except Exception as error:
                send(connection, {"kind": "processing_error", "id": task_id, "op": op, "message": str(error),
                                  "error_type": type(error).__name__,
                                  "cancelled": isinstance(error, InterruptedError)})
    except (EOFError, BrokenPipeError, OSError):
        pass
    finally:
        connection.close()
