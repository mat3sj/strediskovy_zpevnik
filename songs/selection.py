"""The cross-page song selection, kept in the session.

Picking songs for a book out of a library of hundreds means paging and searching
while you choose, so the selection cannot live in the checkboxes of one rendered
page — it lives in the session and the checkboxes merely reflect it. Anonymous
visitors get one too (Django creates a session on first write), so you can build
a PDF without an account.

Order is preserved: the list is the order songs were picked, which the PDF view
falls back on when the reader does not ask for alphabetical.
"""

SESSION_KEY = "song_selection"
MAX_SELECTED = 2000  # a sanity bound, far above any printable songbook


def get_ids(session):
    """Selected song ids, in the order they were picked."""
    return list(session.get(SESSION_KEY) or [])


def set_ids(session, ids):
    """Replace the selection, de-duplicated and order-preserving."""
    seen, ordered = set(), []
    for value in ids:
        try:
            value = int(value)
        except (TypeError, ValueError):
            continue
        if value not in seen:
            seen.add(value)
            ordered.append(value)
    session[SESSION_KEY] = ordered[:MAX_SELECTED]
    session.modified = True
    return session[SESSION_KEY]


def add(session, ids):
    return set_ids(session, get_ids(session) + list(ids))


def remove(session, ids):
    drop = {int(i) for i in ids if str(i).lstrip("-").isdigit()}
    return set_ids(session, [i for i in get_ids(session) if i not in drop])


def clear(session):
    return set_ids(session, [])


def count(session):
    return len(get_ids(session))


def selected_songs(session, queryset):
    """The selected songs from *queryset*, in the order they were picked.

    Ids whose song has since been deleted simply drop out — the session is not
    authoritative about what exists.
    """
    ids = get_ids(session)
    by_id = queryset.in_bulk(ids)
    return [by_id[i] for i in ids if i in by_id]
