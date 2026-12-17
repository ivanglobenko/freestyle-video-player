"""Filling a note through the review window's side panel (it replaced the note dialog)."""
from test_clip_ui import pump


def open_panel(qapp, owner, review, row=None):
    if row is not None:
        review.focus_cut(row)
    if not review.note_panel.isVisible():
        review.action_buttons["note"].click()
    panel = review.note_panel
    pump(qapp, owner, lambda: panel.isVisible() and panel.note is not None
         and panel.note["clip_id"] == review.selected_cut()["clip"]["id"])
    return panel


def save_panel(qapp, owner, panel):
    """Save now and wait for the library's answer."""
    panel.flush()
    pump(qapp, owner, lambda: panel.save_request is None and not panel.dirty)


def fill_note(qapp, owner, review, row=None, **fields):
    panel = open_panel(qapp, owner, review, row)
    for name, value in fields.items():
        if name == "description":
            panel.description.setPlainText(value)
        elif name == "text":
            panel.text.setPlainText(value)
        else:
            getattr(panel, name).setText(value)
    save_panel(qapp, owner, panel)
    return panel
