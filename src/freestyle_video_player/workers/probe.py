"""Real spawn/JSON pipe roundtrip for the early packaging spike."""

import json
import multiprocessing as mp
import os
import platform
import sys


def _probe_child(sender):
    try:
        payload = {"protocol_version": 1, "kind": "worker_ready", "pid": os.getpid(),
                   "python": platform.python_version(), "frozen": bool(getattr(sys, "frozen", False))}
        sender.send_bytes(json.dumps(payload).encode("utf-8"))
    finally:
        sender.close()


def run_worker_probe(timeout: float = 10):
    context = mp.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    child = context.Process(target=_probe_child, args=(sender,), name="fvp-runtime-probe")
    child.start()
    sender.close()
    try:
        if not receiver.poll(timeout):
            raise TimeoutError("Worker startup timed out")
        payload = json.loads(receiver.recv_bytes(maxlength=1024 * 1024))
        child.join(timeout=2)
        if child.is_alive() or child.exitcode != 0:
            raise RuntimeError("Worker did not terminate cleanly")
        if payload.get("protocol_version") != 1 or payload.get("kind") != "worker_ready":
            raise ValueError("Worker protocol mismatch")
        return payload
    finally:
        receiver.close()
        if child.is_alive():
            child.terminate()
            child.join(timeout=2)
        child.close()
