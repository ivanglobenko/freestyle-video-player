"""One clock and bounded load/seek barriers for two independent video engines."""

from copy import deepcopy
from collections import deque
from pathlib import Path
import time

from freestyle_video_player.application.player import Phase
from freestyle_video_player.domain.multicam import bounds, camera_time, locate, seconds, validate_project
from freestyle_video_player.domain.clips import rational


class MulticamController:
    def __init__(self, controllers, clock=time.monotonic):
        self.controllers = list(controllers)
        self.clock = clock
        self.project = None
        self.playing = self.waiting = self.aligning = False
        self._position, self._anchor = 0., None
        self.speed = 1.
        self.indices = [None, None]
        self.present = [False, False]
        self._needs_seek = [True, True]
        self._preview = [None, None]
        self._alignment_saved = None
        self._last_drift = 0.
        self._muted = [None, None]
        self.epoch = 0
        self.error = ""
        self.logs = deque(maxlen=80)

    @property
    def position(self):
        return self._position + ((self.clock() - self._anchor) * self.speed if self._anchor is not None else 0.)

    def _freeze(self, at=None):
        self._position = self.position if at is None else float(at)
        self._anchor = None
        for controller in self.controllers:
            if controller.state.desired_playing:
                controller.pause()

    def set_project(self, value, at=None):
        self.pause()
        self.project = validate_project(value)
        self.error = ""
        self.aligning = False
        self.indices = [None, None]
        self._needs_seek = [True, True]
        self.seek(seconds(self.project.get("position", [0, 1])) if at is None else at)
        self._audio()

    def _audio(self):
        primary = self.project.get("primary", 0) if self.project else 0
        for index, controller in enumerate(self.controllers):
            muted = index != primary
            if self._muted[index] != muted:
                controller.port.set_property("mute", muted, controller.state.generation)
                self._muted[index] = muted

    def pause(self):
        self._freeze()
        self.playing = False
        self.epoch += 1

    def play(self):
        if self.project is None or self.aligning:
            return
        if self.position >= float(bounds(self.project)[1]):
            self.seek(0)
        self.playing = True
        self.error = ""

    def seek(self, value):
        if self.project is None:
            return
        lower, upper = bounds(self.project)
        target = min(float(upper), max(float(lower), float(value)))
        self._freeze(target)
        self._needs_seek = [True, True]
        self.epoch += 1

    def set_speed(self, value):
        self._freeze()
        for controller in self.controllers:
            controller.set_speed(value)
        self.speed = value

    def primary(self, camera):
        self.project["primary"] = camera
        self._audio()

    def _drive(self, camera, index, local):
        controller = self.controllers[camera]
        part = self.project["tracks"][camera]["parts"][index]
        path = part["path"]
        if controller.state.path != Path(path).absolute():
            controller.open(path)
            self._needs_seek[camera] = True
        self.indices[camera] = index
        if controller.state.phase == Phase.ERROR:
            self.error = controller.state.error
            return False
        if not controller.can_control:
            return False
        if self._needs_seek[camera]:
            if controller.state.speed != self.speed:
                controller.set_speed(self.speed)
            controller.seek(float(local))
            self._needs_seek[camera] = False
            return False
        return controller.state.phase != Phase.SEEKING and controller.state.properties.get("_restart_position_ready") is not False

    def tick(self):
        events = []
        for camera, controller in enumerate(self.controllers):
            for event in controller.poll():
                events.append((camera, event))
                if event.kind == "log":
                    self.logs.append({"camera": camera, **event.value})
        if self.project is None:
            return events
        if self.aligning:
            self.present = [value is not None for value in self._preview]
            for camera, target in enumerate(self._preview):
                if target is not None:
                    self._drive(camera, *target)
            return events
        at = self.position
        lower, upper = map(float, bounds(self.project))
        if at >= upper:
            if self.playing or self._anchor is not None:
                self.pause()
            self._position = upper
            at = upper
        # Keep the final frame visible at the exclusive timeline endpoint.
        sample = min(at, upper - 1e-6)
        locations = [locate(self.project, index, sample) for index in range(2)]
        self.present = [location is not None for location in locations]
        ready = []
        for camera, target in enumerate(locations):
            if target is None:
                if self.controllers[camera].state.desired_playing:
                    self.controllers[camera].pause()
                self.indices[camera] = None
                ready.append(True)
            else:
                ready.append(self._drive(camera, *target))
        if self.error:
            self.pause()
            return events
        self.waiting = not all(ready)
        if self.waiting:
            self._freeze(at)
            return events
        if self.playing:
            now = self.clock()
            if now - self._last_drift >= .5:
                self._last_drift = now
                for camera, target in enumerate(locations):
                    if target is not None and abs(self.controllers[camera].state.position - float(target[1])) > max(.12, self.speed * .04):
                        self._needs_seek[camera] = True
                if any(self._needs_seek[camera] for camera, target in enumerate(locations) if target is not None):
                    self._freeze(at)
                    self.waiting = True
                    return events
            if self._anchor is None:
                self._position, self._anchor = at, now
            for camera, target in enumerate(locations):
                controller = self.controllers[camera]
                if target is not None and not controller.state.desired_playing:
                    controller.play()
        else:
            self._freeze(at)
        return events

    def begin_alignment(self):
        self.pause()
        self._alignment_saved = (deepcopy(self.project), self.position)
        self.aligning = True
        self._preview = [locate(self.project, index, self.position) for index in range(2)]

    def preview(self, camera, elapsed):
        if not self.aligning:
            self.begin_alignment()
        at = seconds(elapsed) + (seconds(self.project["offset"]) if camera else 0)
        self._preview[camera] = locate(self.project, camera, at)
        self._needs_seek[camera] = True

    def elapsed(self, camera):
        index = self.indices[camera]
        if index is None:
            return None
        return (seconds(self.project["tracks"][camera]["parts"][index]["start"])
                + seconds(self.controllers[camera].state.position))

    def align_current(self):
        a, b = self.elapsed(0), self.elapsed(1)
        if a is None or b is None or any(self._needs_seek) or any(not controller.can_control or controller.state.phase == Phase.SEEKING
                                       for controller in self.controllers):
            return None
        project = deepcopy(self.project)
        project["offset"] = rational(a - b)
        project["position"] = rational(a)
        self.set_project(project, a)
        return project

    def cancel_alignment(self):
        if self._alignment_saved:
            project, position = self._alignment_saved
            self.set_project(project, position)
        self._alignment_saved = None

    def step_preview(self, camera, delta):
        if self.aligning and self._preview[camera] is not None and not self._needs_seek[camera]:
            self.controllers[camera].step(delta)

    def close(self):
        for controller in self.controllers:
            controller.port.close()
