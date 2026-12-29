"""The catalog of trainings and saved fragments: grouping and search, no Qt."""

from datetime import datetime, timezone

from freestyle_video_player.application.i18n import tr

GROUPINGS = ("training", "date", "spot")


def training_moment(training):
    """When the training happened: the camera's recording time, else when it was opened."""
    value = training.get("recorded_at")
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).astimezone()
    try:
        moment = datetime.fromisoformat(str(training.get("created_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return datetime.fromtimestamp(0, timezone.utc).astimezone()
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone()


def day_text(moment):
    return moment.strftime("%d.%m.%Y")


def matches(card, training, words):
    """Every word of the query is found in the kayaker, trick, note text, training name or spot."""
    if not words:
        return True
    haystack = " ".join(str(value) for value in (
        card.get("athlete"), card.get("trick"), card.get("text"), card.get("description"),
        training.get("name"), training.get("spot"))).casefold()
    return all(word in haystack for word in words)


def group_cards(catalog, grouping="training", query=""):
    """Groups of cards, newest first: [{"key", "title", "training" (or None), "cards"}].

    A fragment whose recording is missing stays listed; trainings without
    fragments are shown only while nothing is searched.
    """
    if grouping not in GROUPINGS:
        raise ValueError(tr("Неизвестная группировка каталога"))
    trainings = {training["id"]: training for training in catalog["trainings"]}
    words = str(query).casefold().split()
    moments = {key: training_moment(training) for key, training in trainings.items()}
    groups = {}
    for card in catalog["cards"]:
        training = trainings.get(card["project_id"])
        if training is None or not matches(card, training, words):
            continue
        groups.setdefault(group_key(training, moments[training["id"]], grouping), []).append(card)
    if not words and grouping == "training":
        for key in trainings:
            groups.setdefault(group_key(trainings[key], moments[key], grouping), [])
    result = []
    for key, cards in groups.items():
        cards.sort(key=lambda card: (-moments[card["project_id"]].timestamp(), card["project_id"], card["begin"]))
        training = trainings.get(key) if grouping == "training" else None
        result.append({"key": key, "title": group_title(key, training, moments, grouping), "training": training,
                       "cards": cards})
    if grouping == "spot":
        result.sort(key=lambda group: (group["key"] == "", group["key"].casefold()))
    elif grouping == "date":
        result.sort(key=lambda group: group["key"], reverse=True)
    else:
        result.sort(key=lambda group: -moments[group["key"]].timestamp())
    return result


def group_key(training, moment, grouping):
    if grouping == "date":
        return moment.date().isoformat()
    if grouping == "spot":
        return training.get("spot", "").strip()
    return training["id"]


def group_title(key, training, moments, grouping):
    if grouping == "date":
        return day_text(datetime.fromisoformat(key))
    if grouping == "spot":
        return key or str(tr("Спот не указан"))
    pieces = [training["name"], day_text(moments[key])]
    if training.get("spot"):
        pieces.append(training["spot"])
    return " · ".join(pieces)
