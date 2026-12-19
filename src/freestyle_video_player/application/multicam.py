"""One clock and bounded load/seek barriers for two independent video engines."""

from copy import deepcopy
from fractions import Fraction
from collections import deque
from bisect import bisect_right
import math
from pathlib import Path
import time

from freestyle_video_player.application.player import Phase
from freestyle_video_player.domain.multicam import (bounds, camera_length, frame_length, locate, nearest_camera_time,
                                                    seconds, validate_project)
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
        self._targets = [None, None]
        self._align_playing = set()
        self.together = False
        self.moved = self.relative_moved = False
        self._last_drift = 0.
        self._muted = [None, None]
        self.epoch = 0
        self.error = ""
        self.logs = deque(maxlen=80)
        self._samples = [None, None]
        self._recovering = set()
        self._last_resync = [-math.inf, -math.inf]
        self._drift_streak = [0, 0]
        self._player_clock = False
        self._stepping = None
        self.metrics = {"hard_resyncs": [0, 0], "speed_corrections": [0, 0], "last_drift_s": [0., 0.]}

    @property
    def preview_cameras(self):
        if self.project is not None and len(self.project["tracks"]) == 1:
            return (0,)
        if self.project is None or self.aligning or self.project.get('secondary_visible', True):
            return (0, 1)
        return (self.project.get('primary', 0),)

    def show_secondary(self, visible):
        if self.project and self.project.get('secondary_visible', True) != visible:
            self._freeze()
            self.project['secondary_visible'] = bool(visible)
            self._needs_seek = [True, True]
            self._recovering.clear()

    def replace_controllers(self, controllers):
        """Recreate presentation without changing the timeline or cut draft."""
        self._position, self._anchor = self.position, None
        self._player_clock = False
        self.controllers = list(controllers)
        self._stepping = None
        self.indices = [None, None]
        self._needs_seek = [True, True]
        self._samples = [None, None]
        self._recovering.clear()
        self._muted = [None, None]
        self._drift_streak = [0, 0]
        self.error = ''
        self._audio()

    @property
    def position(self):
        elapsed = max(0., self.clock() - self._anchor) if self._anchor is not None else 0.
        if self._player_clock:
            elapsed = min(elapsed, .2)
        return self._position + elapsed * self.speed

    def _freeze(self, at=None):
        self._position = self.position if at is None else float(at)
        self._anchor = None
        self._player_clock = False
        for controller in self.controllers:
            if controller.state.desired_playing:
                controller.pause()
            if controller.state.speed != self.speed:
                controller.set_speed(self.speed)

    def set_project(self, value, at=None):
        self.pause()
        self.project = validate_project(value)
        self.timeline_bounds = tuple(map(float, bounds(self.project)))
        offsets = [0, seconds(self.project['offset'])]
        self._starts = [[float(seconds(part['start']) + offsets[camera]) for part in track['parts']]
                        for camera, track in enumerate(self.project['tracks'])]
        self._ends = [[float(seconds(part['start']) + seconds(part['duration']) + offsets[camera])
                       for part in track['parts']] for camera, track in enumerate(self.project['tracks'])]
        self._durations = [[float(seconds(part["duration"])) for part in track["parts"]] for track in self.project["tracks"]]
        self._paths = [[Path(part["path"]).absolute() for part in track["parts"]] for track in self.project["tracks"]]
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
        if self.position >= self.timeline_bounds[1]:
            self.seek(self.timeline_bounds[0])
        self._stepping = None
        self.playing = True
        self.error = ""

    def seek(self, value):
        if self.project is None:
            return
        lower, upper = self.timeline_bounds
        target = min(upper, max(lower, float(value)))
        self._freeze(target)
        self._stepping = None
        self._needs_seek = [True, True]
        self._samples = [None, None]
        self._recovering.clear()
        self._drift_streak = [0, 0]
        self.epoch += 1

    def set_speed(self, value):
        self._freeze()
        for controller in self.controllers:
            controller.set_speed(value)
        self.speed = value

    def primary(self, camera):
        if self.project.get('primary', 0) != camera and not self.project.get('secondary_visible', True):
            self._freeze()
            self._needs_seek = [True, True]
        self.project["primary"] = camera
        for controller in self.controllers:
            if controller.state.speed != self.speed:
                controller.set_speed(self.speed)
        self._drift_streak = [0, 0]
        self._audio()

    def step(self, delta):
        """Show the neighbouring decoded frame of the primary camera.

        The engine decides the exact frame; the common clock then adopts that
        frame's time and the other camera seeks to the matching moment.
        """
        if self.project is None or self.aligning:
            return False
        camera = self.project.get("primary", 0)
        controller = self.controllers[camera]
        if self.indices[camera] is None or self._needs_seek[camera] or not controller.can_control:
            return False
        self.pause()
        controller.step(delta)
        self._stepping = (camera, self.indices[camera], self.clock())
        return True

    def _adopt_step(self):
        camera, index, started = self._stepping
        sample = self._samples[camera]
        if self.indices[camera] != index:
            self._stepping = None
            return
        if sample is None or sample[1] < started or sample[2] != self.controllers[camera].state.generation:
            return
        at = min(self._ends[camera][index], self._starts[camera][index] + max(0., sample[0]))
        if abs(at - self._position) > 1e-6:
            self._position = at
            for other in range(len(self.controllers)):
                if other != camera:
                    self._needs_seek[other] = True

    def location(self, camera, at):
        """Fast playback lookup; exact saved cuts still use domain rationals."""
        if camera >= len(self._starts):
            return None
        at = float(at)
        index = bisect_right(self._starts[camera], at) - 1
        if index < 0 or at >= self._ends[camera][index]:
            return None
        return index, at - self._starts[camera][index]

    def _engine_time(self, camera, now):
        controller, index = self.controllers[camera], self.indices[camera]
        if camera not in self.preview_cameras or index is None or not controller.can_control or controller.state.phase == Phase.SEEKING:
            return None
        duration = self._durations[camera][index]
        sample = self._samples[camera]
        if controller.state.phase == Phase.ENDED:
            return self._ends[camera][index]
        elif sample is not None and sample[2] == controller.state.generation:
            local, when, generation = sample
            if controller.state.desired_playing:
                local += min(max(0., now - when), .2) * controller.state.speed
        else:
            return None
        return min(self._ends[camera][index], self._starts[camera][index] + min(duration, max(0., local)))

    def _reference(self, now):
        for camera in (self.project.get("primary", 0), 1 - self.project.get("primary", 0)):
            at = self._engine_time(camera, now)
            if at is not None:
                return camera, at
        return None

    def _follower_sync(self, now):
        reference = self._reference(now)
        if reference is None:
            return
        master, at = reference
        for camera, controller in enumerate(self.controllers):
            if camera not in self.preview_cameras:
                continue
            if camera == master:
                if controller.state.speed != self.speed:
                    controller.set_speed(self.speed)
                continue
            actual, target = self._engine_time(camera, now), self.location(camera, at)
            if actual is None or target is None or camera in self._recovering:
                continue
            error = actual - at
            self.metrics["last_drift_s"][camera] = error
            tolerance, hard_limit = max(.06, self.speed * .025), max(.35, self.speed * .12)
            if abs(error) <= tolerance:
                self._drift_streak[camera] = 0
                correction = self.speed
            elif abs(error) < hard_limit:
                self._drift_streak[camera] = 0
                correction = max(.1, min(8., self.speed * (1.05 if error < 0 else .95)))
            else:
                self._drift_streak[camera] += 1
                correction = self.speed
                if self._drift_streak[camera] >= 2 and now - self._last_resync[camera] >= 2.:
                    # Seek only the follower. The reference video and audio
                    # keep running while the second engine catches up.
                    controller.seek(target[1])
                    controller.play()
                    self._recovering.add(camera)
                    self._last_resync[camera] = now
                    self._drift_streak[camera] = 0
                    self.metrics["hard_resyncs"][camera] += 1
            if controller.state.speed != correction:
                controller.set_speed(correction)
                self.metrics["speed_corrections"][camera] += 1

    def _drive(self, camera, index, local):
        controller = self.controllers[camera]
        path = self._paths[camera][index]
        if controller.state.path != path or (self.indices[camera] is None and controller.state.phase == Phase.ERROR):
            controller.open(path)
            self._needs_seek[camera] = True
            self._samples[camera] = None
            self._recovering.discard(camera)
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
        if camera in self._recovering and controller.state.phase != Phase.SEEKING:
            self._recovering.discard(camera)
        return controller.state.phase != Phase.SEEKING and controller.state.properties.get("_restart_position_ready") is not False

    def tick(self):
        events = []
        now = self.clock()
        for camera, controller in enumerate(self.controllers):
            for event in controller.poll():
                events.append((camera, event))
                if event.kind == "log":
                    self.logs.append({"camera": camera, **event.value})
                elif event.kind == "property" and event.generation == controller.state.generation:
                    name, value = event.value
                    if name == "time-pos" and isinstance(value, (int, float)) and math.isfinite(value):
                        self._samples[camera] = (float(value), now, event.generation)
        if self.project is None:
            return events
        if self.aligning:
            self._align_tick()
            return events
        if self._stepping is not None and not self.playing:
            self._adopt_step()
        if self.playing and not self.waiting and self._anchor is not None:
            reference = self._reference(now)
            if reference is not None:
                self._position, self._anchor = reference[1], now
            self._player_clock = reference is not None
        at = self.position
        lower, upper = self.timeline_bounds
        if at >= upper:
            if self.playing or self._anchor is not None:
                self.pause()
            self._position = upper
            at = upper
        # Keep the final frame visible at the exclusive timeline endpoint.
        sample = min(at, upper - 1e-6)
        locations = [self.location(index, sample) for index in range(2)]
        self.present = [location is not None for location in locations]
        ready = []
        for camera, target in enumerate(locations):
            if target is None or camera not in self.preview_cameras:
                if self.controllers[camera].state.desired_playing:
                    self.controllers[camera].pause()
                self.indices[camera] = None
                self._needs_seek[camera] = True
                self._samples[camera] = None
                ready.append(True)
            else:
                ready.append(self._drive(camera, *target) or (camera in self._recovering and
                    self.controllers[camera].can_control and self.controllers[camera].state.phase == Phase.SEEKING))
        if self.error:
            self.pause()
            return events
        self.waiting = not all(ready)
        if self.waiting:
            self._freeze(at)
            return events
        if self.playing:
            if now - self._last_drift >= .5:
                self._last_drift = now
                self._follower_sync(now)
            if self._anchor is None:
                self._position, self._anchor = at, now
            for camera, target in enumerate(locations):
                controller = self.controllers[camera]
                if target is not None and camera in self.preview_cameras and camera not in self._recovering and not controller.state.desired_playing:
                    controller.play()
        else:
            self._freeze(at)
        return events

    # Alignment: each camera is moved on its own camera time (from the start
    # of its first part). ``together`` moves both by the same amount, which
    # keeps their offset. Showing the nearest existing frame when a camera has
    # no recording at the current moment is not a move.

    def begin_alignment(self):
        self.pause()
        self._alignment_saved = (deepcopy(self.project), self.position)
        self.aligning = True
        self._align_playing = set()
        self.moved = self.relative_moved = False
        self._preview, self._targets = [None, None], [None, None]
        for camera in range(len(self.project["tracks"])):
            offset = seconds(self.project["offset"]) if camera else 0
            self._show(camera, nearest_camera_time(self.project, camera, seconds(self.position) - offset))

    def _show(self, camera, elapsed):
        elapsed = min(max(Fraction(0), seconds(elapsed)), self.align_limit(camera))
        self._targets[camera] = elapsed
        offset = seconds(self.project["offset"]) if camera else 0
        self._preview[camera] = locate(self.project, camera, elapsed + offset)
        self._needs_seek[camera] = True

    def align_limit(self, camera):
        """The last frame of the camera."""
        last = self.project["tracks"][camera]["parts"][-1]
        return max(Fraction(0), camera_length(self.project, camera) - frame_length(last))

    def preview(self, camera, elapsed, together=None):
        """Show camera time ``elapsed``; together, the other camera moves by the same amount."""
        if not self.aligning:
            self.begin_alignment()
        together = self.together if together is None else together
        elapsed = seconds(elapsed)
        if together:
            self.shift(elapsed - seconds(self.align_elapsed(camera)))
            return
        self.pause_preview(camera)
        if elapsed != self._targets[camera]:
            self.moved = self.relative_moved = True
        self._show(camera, nearest_camera_time(self.project, camera, elapsed))

    def shift(self, delta):
        """Move both cameras by ``delta`` seconds; the record edge stops both."""
        delta = seconds(delta)
        cameras = range(len(self.project["tracks"]))
        current = {camera: seconds(self.align_elapsed(camera)) for camera in cameras}
        for camera in cameras:
            delta = min(delta, self.align_limit(camera) - current[camera])
            delta = max(delta, -current[camera])
        playing = bool(self._align_playing)
        for camera in cameras:
            self.pause_preview(camera)
        if delta:
            self.moved = True
            for camera in cameras:
                self._show(camera, current[camera] + delta)
        if playing:
            self.play_preview(0, True)

    def jump(self, camera, delta, together=None):
        together = self.together if together is None else together
        if together:
            self.shift(delta)
        else:
            self.preview(camera, min(self.align_limit(camera), max(Fraction(0), seconds(self.align_elapsed(camera)) + seconds(delta))), False)

    def align_elapsed(self, camera):
        """Camera time on screen: the engine's frame once settled, else the requested time."""
        controller, index = self.controllers[camera], self.indices[camera]
        target = self._preview[camera]
        settled = (target is not None and index == target[0] and not self._needs_seek[camera]
                   and controller.can_control and controller.state.phase != Phase.SEEKING)
        if settled:
            return float(self.elapsed(camera))
        return float(self._targets[camera]) if self._targets[camera] is not None else None

    def elapsed(self, camera):
        index = self.indices[camera]
        if index is None:
            return None
        return (seconds(self.project["tracks"][camera]["parts"][index]["start"])
                + seconds(self.controllers[camera].state.position))

    def preview_playing(self, camera):
        return camera in self._align_playing

    def play_preview(self, camera, together=None):
        together = self.together if together is None else together
        cameras = range(len(self.project["tracks"])) if together else (camera,)
        if not together:
            self.relative_moved = True
        self.moved = True
        for index in cameras:
            if self._targets[index] is not None and self._targets[index] >= self.align_limit(index) and together:
                return  # A camera at its last frame: both stay.
        for index in cameras:
            self._align_playing.add(index)

    def pause_preview(self, camera, together=False):
        cameras = range(len(self.project["tracks"])) if together else (camera,)
        for index in cameras:
            if index in self._align_playing:
                self._align_playing.discard(index)
                controller = self.controllers[index]
                if controller.state.desired_playing:
                    controller.pause()
                at = self.elapsed(index)
                if at is not None and self._preview[index] is not None and self._preview[index][0] == self.indices[index]:
                    self._targets[index] = min(at, self.align_limit(index))
                    self._preview[index] = (self._preview[index][0], at - seconds(self.project["tracks"][index]["parts"][self._preview[index][0]]["start"]))

    def toggle_preview(self, camera, together=None):
        together = self.together if together is None else together
        if camera in self._align_playing:
            self.pause_preview(camera, together)
        else:
            self.play_preview(camera, together)

    def _align_tick(self):
        self.present = [value is not None for value in self._preview]
        stop_all = False
        for camera, target in enumerate(self._preview):
            if target is None:
                continue
            ready = self._drive(camera, *target)
            if camera not in self._align_playing:
                at = self.elapsed(camera) if ready and self.indices[camera] == target[0] else None
                if at is not None and at != self._targets[camera]:
                    # Follow frame steps so a later re-seek keeps the frame.
                    self._targets[camera] = at
                    self._preview[camera] = (target[0], at - seconds(self.project["tracks"][camera]["parts"][target[0]]["start"]))
                continue
            controller = self.controllers[camera]
            parts = self.project["tracks"][camera]["parts"]
            index = target[0]
            at = self.elapsed(camera)
            ended = controller.state.phase == Phase.ENDED or (at is not None and at >= self.align_limit(camera))
            if ended and index + 1 < len(parts) and controller.state.phase == Phase.ENDED:
                # Contiguous or not, playback continues with the next part.
                self._preview[camera] = (index + 1, Fraction(0))
                self._targets[camera] = seconds(parts[index + 1]["start"])
                self._needs_seek[camera] = True
            elif ended and index + 1 >= len(parts):
                if self.together:
                    stop_all = True
                else:
                    self.pause_preview(camera)
            elif ready and not controller.state.desired_playing:
                controller.play()
        if stop_all:
            self.pause_preview(0, True)

    def shift_value(self):
        """Camera 2 offset the apply button would save."""
        if not self.relative_moved:
            return seconds(self._alignment_saved[0]["offset"]) if self._alignment_saved else seconds(self.project["offset"])
        a, b = self.align_elapsed(0), self.align_elapsed(1)
        if a is None or b is None:
            return None
        return seconds(a) - seconds(b)

    def alignment_ready(self):
        return (not self._align_playing and not any(self._needs_seek[c] for c in range(len(self.project["tracks"])))
                and all(c.can_control and c.state.phase != Phase.SEEKING for c in self.controllers[:len(self.project["tracks"])])
                and all(value is not None for value in self._preview[:len(self.project["tracks"])]))

    def align_current(self, primary=None):
        """Save the alignment: a new offset only when the cameras moved apart."""
        if not self.alignment_ready():
            return None
        project = deepcopy(self._alignment_saved[0] if self._alignment_saved else self.project)
        project.pop("cuts", None)
        if primary is not None:
            project["primary"] = primary
        if self.relative_moved:
            a, b = self.elapsed(0), self.elapsed(1)
            project["offset"] = rational(a - b)
            at = a
        elif self.moved:
            camera = project.get("primary", 0)
            at = self.elapsed(camera) + (seconds(project["offset"]) if camera else 0)
        else:
            at = seconds(self._alignment_saved[1])
        project["position"] = rational(at)
        self._align_playing = set()
        self._alignment_saved = None
        self.set_project(project, at)
        return project

    def cancel_alignment(self):
        self._align_playing = set()
        if self._alignment_saved:
            project, position = self._alignment_saved
            self.set_project(project, position)
        self._alignment_saved = None
        self.aligning = False

    def step_preview(self, camera, delta, together=None):
        together = self.together if together is None else together
        if not self.aligning or self._preview[camera] is None:
            return
        if together:
            part = self.project["tracks"][camera]["parts"][self._preview[camera][0]]
            self.shift(frame_length(part) * delta)
            return
        if self._needs_seek[camera]:
            return
        self.pause_preview(camera)
        self.relative_moved = self.moved = True
        self.controllers[camera].step(delta)

    def close(self):
        for controller in self.controllers:
            controller.port.close()
