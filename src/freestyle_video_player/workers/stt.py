"""One CPU transcription at a time; no network and no SQLite in the child."""

def stt_main(connection, cancel, initial):
    import os
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from freestyle_video_player.application.worker_service import receive, send
    from freestyle_video_player.adapters.speech import Transcriber
    transcriber = Transcriber()
    try:
        while not cancel.is_set():
            if not connection.poll(0.1):
                continue
            message = receive(connection)
            if message["op"] == "close":
                return
            job = message["job"]
            try:
                result = transcriber.transcribe(job)
                send(connection, {"kind": "stt_result", "job_id": job["id"], "result": result})
            except Exception as error:
                send(connection, {"kind": "stt_error", "job_id": job["id"], "message": str(error)})
    except (OSError, EOFError):
        pass
