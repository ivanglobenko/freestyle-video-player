"""The catalog of trainings and saved fragments: grouping and search, no Qt."""

from datetime import datetime, timezone

from freestyle_video_player.application.i18n import tr

GROUPINGS = ("training", "date", "spot")
MARKS = ("favorite", "analysis")
FILTERS = ("athlete", "trick", "direction", "rating", "day") + MARKS
NONE = "-"  # a filter value meaning "not set": no direction, no grade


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


def athlete_of(card, default_athlete=""):
    return card.get("athlete") or default_athlete


def haystack(card):
    """The searchable text of a card, lower-cased once per catalog load."""
    value = card.get("_haystack")
    if value is None:
        value = card["_haystack"] = " ".join(str(card.get(key) or "") for key in (
            "athlete", "trick", "text", "description")).casefold()
    return value


def matches(card, training, words, default_athlete=""):
    """Every word of the query is found in the kayaker, trick, note text, training name or spot."""
    if not words:
        return True
    text = haystack(card)
    extra = None
    for word in words:
        if word in text:
            continue
        if extra is None:
            extra = " ".join((str(training.get("name") or ""), str(training.get("spot") or ""),
                              "" if card.get("athlete") else default_athlete)).casefold()
        if word not in extra:
            return False
    return True


def passes(card, day, filters, default_athlete=""):
    """Every chosen filter holds; NONE asks for an empty direction or grade."""
    for key, wanted in filters.items():
        if key in MARKS:
            if not card.get(key):
                return False
        elif key == "day":
            if day != wanted:
                return False
        elif key == "athlete":
            if athlete_of(card, default_athlete).casefold() != str(wanted).casefold():
                return False
        elif key == "trick":
            if str(card.get("trick") or "").casefold() != str(wanted).casefold():
                return False
        elif (card.get(key) or NONE) != wanted:  # direction, rating
            return False
    return True


def filter_choices(catalog, default_athlete=""):
    """Values the filters can take: kayakers, tricks and days of the saved fragments."""
    trainings = {training["id"]: training for training in catalog["trainings"]}
    athletes, tricks, days = {}, {}, set()
    for card in catalog["cards"]:
        athlete, trick = athlete_of(card, default_athlete), str(card.get("trick") or "")
        if athlete:
            athletes.setdefault(athlete.casefold(), athlete)
        if trick:
            tricks.setdefault(trick.casefold(), trick)
        if card["project_id"] in trainings:
            days.add(card["project_id"])
    days = {training_moment(trainings[key]).date().isoformat() for key in days}
    return {"athlete": sorted(athletes.values(), key=str.casefold), "trick": sorted(tricks.values(), key=str.casefold),
            "day": sorted(days, reverse=True)}


def group_cards(catalog, grouping="training", query="", filters=None, default_athlete=""):
    """Groups of cards, newest first: [{"key", "title", "training" (or None), "cards"}].

    Filters (FILTERS keys) and the query words all have to hold. A fragment
    whose recording is missing stays listed; trainings without fragments are
    shown only while nothing is searched or filtered.
    """
    if grouping not in GROUPINGS:
        raise ValueError(tr("Неизвестная группировка каталога"))
    filters = {key: value for key, value in (filters or {}).items() if value not in (None, "", False)}
    if set(filters) - set(FILTERS):
        raise ValueError(tr("Неизвестный фильтр каталога"))
    trainings = {training["id"]: training for training in catalog["trainings"]}
    words = str(query).casefold().split()
    moments = {key: training_moment(training) for key, training in trainings.items()}
    days = {key: moment.date().isoformat() for key, moment in moments.items()}
    keys = {key: group_key(trainings[key], moments[key], grouping) for key in trainings}
    groups = {}
    for card in catalog["cards"]:
        project = card["project_id"]
        training = trainings.get(project)
        if (training is None or (filters and not passes(card, days[project], filters, default_athlete))
                or not matches(card, training, words, default_athlete)):
            continue
        groups.setdefault(keys[project], []).append(card)
    if not words and not filters and grouping == "training":
        for key in trainings:
            groups.setdefault(keys[key], [])
    order = {key: -moment.timestamp() for key, moment in moments.items()}
    result = []
    for key, cards in groups.items():
        cards.sort(key=lambda card: (order[card["project_id"]], card["project_id"], card["begin"]))
        training = trainings.get(key) if grouping == "training" else None
        result.append({"key": key, "title": group_title(key, training, moments, grouping), "training": training,
                       "cards": cards})
    if grouping == "spot":
        result.sort(key=lambda group: (group["key"] == "", group["key"].casefold()))
    elif grouping == "date":
        result.sort(key=lambda group: group["key"], reverse=True)
    else:
        result.sort(key=lambda group: order[group["key"]])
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
