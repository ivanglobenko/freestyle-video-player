"""Qt-driven visible player smoke sequence, not the S01 acceptance benchmark."""

from freestyle_video_player.application.i18n import tr

from pathlib import Path
import time

from PySide6.QtCore import QObject, QTimer

from freestyle_video_player.application.player import Phase


class PlayerProbe(QObject):
    def __init__(self, window, media: list[str], finish, timeout=20):
        super().__init__(window)
        self.window = window
        self.media = list(media)
        self.finish = finish
        self.timeout = timeout
        self.results = []
        self.index = -1
        self.steps = []
        self.current = None
        self.deadline = 0
        self.file_result = None
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def next_file(self):
        self.index += 1
        if self.index >= len(self.media):
            self.timer.stop()
            self.finish(all(row["passed"] for row in self.results), self.results)
            return
        if self.window.controller is None:
            self.timer.stop()
            self.finish(False, [{"passed": False, "error": self.window.message_detail.text()}])
            return
        self.file_result = {"file_name": Path(self.media[self.index]).name, "passed": True, "steps": []}
        self.results.append(self.file_result)
        state = lambda: self.window.controller.state
        ready = lambda: self.window.controller.can_control
        self.steps = [
            ("open_paused", lambda: self.window.open_media(self.media[self.index]),
             lambda: ready() and state().phase == Phase.PAUSED and bool(state().duration)),
            ("play", self.play,
             lambda: state().phase == Phase.PLAYING and state().properties.get("pause") is False
             and state().position >= self.play_start + 0.2),
            ("pause", lambda: self.window.run_action("play_pause"),
             lambda: state().phase == Phase.PAUSED and state().properties.get("pause") is True),
            ("speed_2x", lambda: self.window.controller.set_speed(2),
             lambda: state().properties.get("speed") == 2),
            ("seek_middle", lambda: self.window.controller.seek(state().duration / 2),
             lambda: state().phase == Phase.PAUSED and abs(state().position - state().duration / 2) <= 0.3),
            ("step_forward", self.step_forward, lambda: state().position > self.step_start),
            ("step_backward", self.step_backward, lambda: state().position < self.step_start),
            ("seek_back_3s", self.back_3, lambda: state().phase == Phase.PAUSED
             and abs(state().position - self.seek_target) <= 0.3),
            ("seek_forward_3s", self.forward_3, lambda: state().phase == Phase.PAUSED
             and abs(state().position - self.seek_target) <= 0.3),
            ("fullscreen_enter", lambda: self.window.toggle_fullscreen(), lambda: self.window.isFullScreen()),
            ("fullscreen_leave", lambda: self.window.toggle_fullscreen(), lambda: not self.window.isFullScreen()),
        ]

    def play(self):
        self.play_start = self.window.controller.state.position
        self.window.run_action("play_pause")

    def step_forward(self):
        self.step_start = self.window.controller.state.position
        self.window.run_action("step_forward")

    def step_backward(self):
        self.step_start = self.window.controller.state.position
        self.window.run_action("step_back")

    def back_3(self):
        self.seek_target = max(0, self.window.controller.state.position - 3)
        self.window.run_action("back")

    def forward_3(self):
        state = self.window.controller.state
        self.seek_target = min(state.duration, state.position + 3)
        self.window.run_action("forward")

    def tick(self):
        now = time.monotonic()
        if self.current:
            name, condition, started = self.current
            error = self.window.controller.state.error if self.window.controller else tr("Нет видеодвижка")
            if condition() and not error:
                self.file_result["steps"].append({"name": name, "passed": True, "elapsed_s": now - started})
                self.current = None
            elif now >= self.deadline or error:
                self.file_result["steps"].append({"name": name, "passed": False,
                                                  "elapsed_s": now - started, "error": error or "timeout"})
                self.file_result["passed"] = False
                # Do not issue another file load while an old native load is stuck.
                self.timer.stop()
                self.finish(False, self.results)
                return
            else:
                return
        if not self.steps:
            self.next_file()
            if not self.steps:
                return
        name, action, condition = self.steps.pop(0)
        self.current = (name, condition, now)
        self.deadline = now + self.timeout
        try:
            action()
        except (OSError, RuntimeError, ValueError) as error:
            self.file_result["passed"] = False
            self.file_result["steps"].append({"name": name, "passed": False, "error": str(error)})
            self.timer.stop()
            self.finish(False, self.results)
