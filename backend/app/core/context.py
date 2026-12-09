"""The user on whose behalf the current request runs (None for background jobs, seeding and scripts).

Set once per request by the auth dependency (app.api.auth); services and column defaults read it to record who
did what, so business functions do not need an extra parameter everywhere."""

from contextvars import ContextVar

current_user_id: ContextVar[int | None] = ContextVar("current_user_id", default=None)


def acting_user_id() -> int | None:
    return current_user_id.get()
