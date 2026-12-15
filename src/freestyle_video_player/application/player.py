"""Transport intent and bounded command flow for the initial player harness."""

from freestyle_video_player.application.i18n import tr

from dataclasses import dataclass, field
from enum import StrEnum
import math
from pathlib import Path
from typing import Protocol


class Phase(StrEnum):
    EMPTY = "empty"
    LOADING = "loading"
    PAUSED = "paused"
    PLAYING = "playing"
    SEEKING = "seeking"
    ENDED = "ended"
    ERROR = "error"


@dataclass(frozen=True)
class PlayerEvent:
    kind: str
    generation: int
    value: object = None


class PlayerPort(Protocol):
    def load(self, path: Path, generation: int) -> None: ...
    def command(self, args: tuple[str, ...], generation: int) -> None: ...
    def set_property(self, name: str, value: object, generation: int) -> None: ...
    def set_recording_status(self, text: str, generation: int) -> None: ...
    def poll(self) -> list[PlayerEvent]: ...
    def close(self) -> None: ...


@dataclass
class PlayerState:
    generation: int = 0
    path: Path | None = None
    phase: Phase = Phase.EMPTY
    position: float = 0.0
    duration: float | None = None
    speed: float = 1.0
    desired_playing: bool = False
    error: str = ""
    properties: dict = field(default_factory=dict)


class PlayerController:
    def __init__(self, port: PlayerPort):
        self.port = port
        self.state = PlayerState()
        self._engine_generation = 0
        self._loading = False
        self._ready = False
        self._pending_open: tuple[Path, int] | None = None
        self._seek_target: float | None = None
        self._pending_seek: float | None = None
        self._steps_pending = 0

    @property
    def can_control(self):
        return self._ready and not self._loading and self.state.phase != Phase.ERROR

    def open(self, path: str | Path):
        raw = str(path)
        if "://" in raw or "\0" in raw:
            raise ValueError(tr("Открывайте локальный видеофайл"))
        path = Path(path).absolute()
        self.state.generation += 1
        self.state.path = path
        self.state.phase = Phase.LOADING
        self.state.position = 0.0
        self.state.duration = None
        self.state.desired_playing = False
        self.state.error = ""
        self.state.properties.clear()
        self._ready = False
        self._seek_target = self._pending_seek = None
        self._steps_pending = 0
        request = (path, self.state.generation)
        if self._loading:
            self._pending_open = request
        else:
            self._begin_load(*request)

    def _begin_load(self, path, generation):
        self._loading = True
        self._engine_generation = generation
        try:
            self.port.load(path, generation)
        except RuntimeError as error:
            self._loading = False
            self.state.phase = Phase.ERROR
            self.state.error = str(error)
            raise

    def toggle_pause(self):
        if not self.can_control:
            return
        self.state.error = ""
        if self.state.phase == Phase.ENDED:
            self.state.desired_playing = True
            self.seek(0)
        else:
            self.state.desired_playing = not self.state.desired_playing
        self.port.set_property("pause", not self.state.desired_playing, self.state.generation)
        if self._seek_target is None:
            self.state.phase = Phase.PLAYING if self.state.desired_playing else Phase.PAUSED

    def set_speed(self, speed: float):
        if not math.isfinite(speed) or not 0.1 <= speed <= 8:
            raise ValueError(tr("Скорость должна быть от 0.1× до 8×"))
        self.state.speed = speed
        self.state.error = ""
        if self.can_control:
            self.port.set_property("speed", speed, self.state.generation)

    def pause(self):
        if not self.can_control:
            return
        self.port.set_property("pause", True, self.state.generation)
        self.state.desired_playing = False
        if self._seek_target is None:
            self.state.phase = Phase.PAUSED

    def play(self):
        if self.can_control:
            self.state.desired_playing = True
            self.port.set_property("pause", False, self.state.generation)
            if self._seek_target is None:
                self.state.phase = Phase.PLAYING

    def seek(self, target: float):
        if not self.can_control or not math.isfinite(target):
            return
        self.state.error = ""
        target = max(0.0, target)
        if self.state.duration is not None:
            target = min(target, self.state.duration)
        if self._seek_target is not None:
            self._pending_seek = target
            return
        self.port.command(("seek", format(target, ".9f"), "absolute+exact"), self.state.generation)
        self._seek_target = target
        self.state.properties["_restart_position_ready"] = False
        self.state.phase = Phase.SEEKING

    def seek_relative(self, delta: float):
        base = self._pending_seek
        if base is None:
            base = self._seek_target if self._seek_target is not None else self.state.position
        self.seek(base + delta)

    def step(self, delta: int):
        if not self.can_control or self._seek_target is not None or self._steps_pending >= 32:
            return
        if delta not in (-1, 1):
            raise ValueError("Frame step must be -1 or +1")
        self.state.error = ""
        self.state.desired_playing = False
        self.state.phase = Phase.PAUSED
        self.port.set_property("pause", True, self.state.generation)
        self.port.command(("frame-step" if delta > 0 else "frame-back-step",), self.state.generation)
        self._steps_pending += 1

    def handle(self, event: PlayerEvent):
        # An old load must release its slot even when its view is obsolete.
        if event.generation == self._engine_generation and self._loading:
            if event.kind in ("restarted", "error"):
                self._loading = False
                if self._pending_open:
                    request, self._pending_open = self._pending_open, None
                    self._begin_load(*request)
                    return
        if event.generation != self.state.generation:
            return
        if self.state.phase == Phase.ERROR and event.kind != "error":
            return
        if event.kind == "error":
            self.state.phase = Phase.ERROR
            self.state.error = str(event.value)
            self.state.desired_playing = False
            self._ready = False
            self._seek_target = self._pending_seek = None
        elif event.kind == "command_error":
            self.state.error = event.value["message"]
            if event.value["kind"] == "command":
                self._seek_target = self._pending_seek = None
            if event.value["kind"] == "property" and "pause" in self.state.properties:
                self.state.desired_playing = not self.state.properties["pause"]
            self.state.phase = Phase.PLAYING if self.state.desired_playing else Phase.PAUSED
        elif event.kind == "restarted":
            if not self._ready:
                self._ready = True
                self.port.set_property("speed", self.state.speed, event.generation)
            self._seek_target = None
            if self._pending_seek is not None:
                target, self._pending_seek = self._pending_seek, None
                self.seek(target)
            else:
                self.state.properties["_restart_position_ready"] = event.value is not False
                self.state.phase = Phase.PLAYING if self.state.desired_playing else Phase.PAUSED
        elif event.kind == "step_ack":
            # This releases queue capacity only; it does not verify frame identity.
            self._steps_pending = max(0, self._steps_pending - 1)
        elif event.kind == "property":
            name, value = event.value
            self.state.properties[name] = value
            if name == "time-pos" and isinstance(value, (int, float)) and math.isfinite(value):
                self.state.position = max(0, value)
                if self._seek_target is None and self._ready and not self._loading:
                    self.state.properties["_restart_position_ready"] = True
            elif name == "duration" and isinstance(value, (int, float)) and math.isfinite(value):
                self.state.duration = max(0, value)
            elif name == "eof-reached" and value and self.can_control:
                self.state.properties["_ended_playing"] = self.state.desired_playing
                self.state.phase = Phase.ENDED
                self.state.desired_playing = False

    def poll(self):
        events = self.port.poll()
        for event in events:
            self.handle(event)
        return events
