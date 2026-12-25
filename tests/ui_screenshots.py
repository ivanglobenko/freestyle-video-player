"""Screenshots of the redesigned states 01–07 (not part of the normal test run).

Run:  QT_QPA_PLATFORM="offscreen:configfile=<screen.json>" UI_SHOTS=artifacts/ui-redesign \
      UI_FRAMES=<video> .venv/bin/python -m pytest -q tests/ui_screenshots.py

The test double does not draw video, so a still frame from ``UI_FRAMES`` (or a
plain colour) is painted where each camera's picture is. The fullscreen bar and
the after-clip card are separate windows and are painted at their screen place.
"""
import os
import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from note_panel_helpers import fill_note, open_panel
from test_clip_ui import pump
from test_multicam import real_project
from test_multicam_ui import camera_window, settle  # noqa: F401  (fixture)
from test_unified_review import opened, unified  # noqa: F401  (fixture)

OUT = Path(os.environ.get("UI_SHOTS", "artifacts/ui-redesign"))
pytestmark = pytest.mark.skipif(not os.environ.get("UI_SHOTS"), reason="screenshots only on request")


def frames():
    source = os.environ.get("UI_FRAMES")
    if not source:
        return [None, None]
    import av
    result = []
    with av.open(source) as container:
        stream = container.streams.video[0]
        for at in (12, 40):
            container.seek(int(at / stream.time_base), stream=stream)
            frame = next(container.decode(stream))
            image = frame.to_image().convert("RGB")
            result.append(QImage(image.tobytes(), image.width, image.height, 3 * image.width,
                                 QImage.Format.Format_RGB888).copy())
    return result


FRAMES = None


def shot(owner, window, name):
    global FRAMES
    if FRAMES is None:
        FRAMES = frames()
    for _ in range(5):
        owner.window().repaint()
    image = owner.grab().toImage()
    painter = QPainter(image)
    origin = owner.mapToGlobal(QPoint(0, 0))
    for camera, card in enumerate(window.stage.cards):
        surface = card.surface
        if not surface.isVisible():
            continue
        rect = QRect(surface.mapTo(owner, QPoint(0, 0)), surface.size())
        painter.fillRect(rect, QColor("#000000"))
        frame = FRAMES[camera % 2]
        if frame is None:
            painter.fillRect(rect, QColor("#4f6f73" if camera == 0 else "#46666a"))
            continue
        scaled = frame.scaled(rect.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        painter.drawImage(rect.left() + (rect.width() - scaled.width()) // 2,
                          rect.top() + (rect.height() - scaled.height()) // 2, scaled)
    for overlay in (window.fullscreen_bar, window.clip_card):
        if overlay.isVisible():
            painter.drawPixmap(overlay.geometry().topLeft() - origin, overlay.grab())
    painter.end()
    OUT.mkdir(parents=True, exist_ok=True)
    image.save(str(OUT / name))


def two_camera_session(qapp, fixture, authored_media, tmp_path):
    owner, window, players = fixture
    owner.resize(1440, 810)
    window.auto_voice.setChecked(False)
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle(window.controller, players[1:])
    for index in range(7):
        pump(qapp, owner, window.can_mark)
        window.create_cut([4 + index * 3, 20], [6 + index * 3, 20])
        pump(qapp, owner, lambda: not window.pending)
    pump(qapp, owner, lambda: window.cuts.count() == 7)
    for row, value in enumerate((("Ivan", "Заходной Loop"), ("Ivan", "Spin"), ("Анна", "Blunt"), None,
                                 ("Анна", "Roundhouse"))):
        if value:
            fill_note(qapp, owner, window, row, athlete=value[0], trick=value[1])
    window.note_panel.close_panel()
    # Where the camera analysis saw a kayaker: the thin line under the scale.
    window.analysis.runs[0] = [{"intervals": [[1., 3.5], [6., 9.], [12.5, 14.]], "unknown_intervals": [], "start": 0.,
                                "covered_until": 30., "state": "complete"}] + window.analysis.runs[0][1:]
    window.update_presence()
    window.seek(2.6)
    settle(window.controller, players[1:])
    return owner, window, players


@pytest.mark.qt
def test_two_camera_states(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = two_camera_session(qapp, camera_window, authored_media, tmp_path)
    window.focus_cut(6)
    shot(owner, window, "04-window-two-cameras.png")

    panel = open_panel(qapp, owner, window, 2)
    pump(qapp, owner, lambda: panel.athlete_flow.count() > 0)
    panel.direction_buttons["right"].click()
    panel.rating_buttons["bad"].click()
    panel.description.setPlainText("Поздно загрузила нос")
    shot(owner, window, "06-window-note-open.png")
    panel.close_panel()

    window.alignment()
    pump(qapp, owner, lambda: window.alignment_view.active)
    for _ in range(30):
        qapp.processEvents()
        owner._tick()
    shot(owner, window, "07-align-cameras.png")
    window.finish_alignment(False)

    window.toggle_fullscreen()
    pump(qapp, owner, lambda: window.isFullScreen())
    window.update_overlays()
    window._last_cursor = QPoint(3, 3)
    window.update_overlays()  # the mouse moved: the bar appears
    shot(owner, window, "02-fullscreen-watch.png")

    pump(qapp, owner, window.can_mark)
    window.create_cut([4 + 21, 20], [6 + 21, 20])
    pump(qapp, owner, lambda: window.clip_card.isVisible() and window.clip_card.tricks.count() > 0)
    window.update_overlays()
    shot(owner, window, "03-fullscreen-after-clip.png")
    window.clip_card.dismiss()

    window.focus_cut(2)
    window.toggle_note_panel()
    pump(qapp, owner, lambda: window.note_panel.note is not None and window.note_panel.athlete_flow.count() > 0)
    window.update_overlays()
    shot(owner, window, "01-fullscreen-notes.png")
    window.note_panel.close_panel()
    window.toggle_fullscreen()


@pytest.mark.qt
def test_one_camera_state(qapp, unified, authored_media, tmp_path):
    owner, review, players = unified
    owner.resize(1440, 810)
    first = tmp_path / "00339.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", first)
    owner.open_videos([first])
    pump(qapp, owner, lambda: opened(review))
    settle(review.controller, review.ports)
    for index in range(4):
        pump(qapp, owner, review.can_mark)
        review.create_cut([2 + index * 4, 20], [4 + index * 4, 20])
        pump(qapp, owner, lambda: not review.pending)
    fill_note(qapp, owner, review, 0, athlete="Ivan", trick="Заходной Loop")
    fill_note(qapp, owner, review, 1, athlete="Ivan", trick="Spin")
    review.note_panel.close_panel()
    review.focus_cut(3)
    shot(owner, review, "05-window-one-camera.png")
