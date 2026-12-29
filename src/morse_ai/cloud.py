"""Shared request limits for scheduled workers."""

import os
from collections.abc import Callable, Mapping
from uuid import UUID, uuid4

import psycopg
from dotenv import dotenv_values


def check(
    modes: Mapping[str, str], *, reserve: bool = False, token: UUID | None = None
) -> dict[str, str]:
    if not modes:
        return {}
    if reserve and len(modes) != 1:
        raise ValueError("Reserve one call at a time")
    dsn = database_url()
    try:
        return query(modes, reserve, token, dsn)
    except psycopg.Error as exc:
        raise ValueError("Cloud check failed") from exc


def database_url() -> str:
    dsn = os.getenv("NEWS_DATABASE_URL") or dotenv_values(".env", interpolate=False).get(
        "NEWS_DATABASE_URL"
    )
    if not dsn:
        raise ValueError("Missing news database")
    return dsn


def query(modes: Mapping[str, str], reserve: bool, token: UUID | None, dsn: str) -> dict[str, str]:
    with psycopg.connect(
        dsn, connect_timeout=10, sslmode="require", prepare_threshold=None, autocommit=True
    ) as db:
        if reserve and token:
            url, mode = next(iter(modes.items()))
            rows = db.execute(
                "select %s::text, news.reserve_guarded(%s,%s,%s)", (url, url, mode, token)
            ).fetchall()
        elif reserve:
            url, mode = next(iter(modes.items()))
            rows = db.execute(
                "select %s::text, news.reserve_ai(%s,%s)", (url, url, mode)
            ).fetchall()
        else:
            rows = db.execute(
                "select u, news.ai_mode(u,m) from unnest(%s::text[],%s::text[]) t(u,m)",
                (list(modes), list(modes.values())),
            ).fetchall()
    result = {}
    for url, chosen in rows:
        if chosen == "limit":
            print("Daily cloud request limit reached.")
            return {}
        if chosen == "skip":
            continue
        if chosen == "missing":
            print("Run sync before cloud processing.")
            raise ValueError("Missing metadata")
        if chosen != modes[url] and not (modes[url] == "both" and chosen in ("ko", "en")):
            raise ValueError("Unexpected mode")
        result[url] = chosen
    return result


def reserve_call(url: str, mode: str, guard: Callable[[], None] | None) -> str | None:
    if guard is None:
        return check({url: mode}, reserve=True).get(url)
    token = uuid4()
    selected = check({url: mode}, reserve=True, token=token).get(url)
    if selected:
        try:
            guard()
        except TimeoutError:
            with psycopg.connect(
                database_url(),
                connect_timeout=10,
                sslmode="require",
                prepare_threshold=None,
                autocommit=True,
            ) as db:
                db.execute("select news.cancel_unsent(%s)", (token,))
            raise
    return selected
