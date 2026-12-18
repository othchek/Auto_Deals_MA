"""`uv run autodeals login-facebook | scrape | serve | status`."""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from . import config, pipeline, storage
from .models import SOURCES

LOGIN_HINT = 'Facebook session expired: run "uv run autodeals login-facebook".'


def _db(args) -> Path:
    return args.db or config.DB_PATH


def _cmd_scrape(args) -> int:
    candidates = [args.source] if args.source else list(SOURCES)
    sources = [s for s in candidates if not args.city or args.city in pipeline.cities_for(s)]
    if not sources:
        print(f"unknown city {args.city!r}", file=sys.stderr)
        for s in candidates:
            print(f"  {s} cities: {', '.join(pipeline.cities_for(s))}", file=sys.stderr)
        return 2

    conn = storage.connect(_db(args))
    failed = False
    try:
        for source in sources:
            if source == "facebook":
                ok, reason = pipeline.facebook_allowed(conn, datetime.now())
                if not ok:
                    print(f"facebook: skipped ({reason})")
                    failed = failed or args.source == "facebook"
                    continue
            cities = [args.city] if args.city else None
            summaries = pipeline.run_scrape(conn, source, cities, factory=pipeline.default_factory)
            for s in summaries:
                print(f"{s.source}/{s.city_slug}: {s.n_cars} cars, status={s.status}")
                if s.error:
                    print(f"  {s.error}")
                failed = failed or s.status != "ok"
            if any(s.status == "login_required" for s in summaries):
                print(LOGIN_HINT)
    finally:
        conn.close()
    return 1 if failed else 0


def _cmd_login(args) -> int:
    from .scrapers.facebook import login_interactive

    profile_dir = args.profile_dir or config.PROFILE_DIR
    print(f"Opening a browser with profile {profile_dir}. Log in to Facebook by hand, then close the window.")
    login_interactive(profile_dir)
    return 0


def _cmd_serve(args) -> int:
    import uvicorn

    from .web.app import create_app

    db = _db(args)
    sched = pipeline.Scheduler(db)
    if not args.no_schedule:
        sched.start()
    print(f"Auto Deals MA on http://127.0.0.1:{args.port}")
    try:
        uvicorn.run(create_app(db, scheduler=sched), host="127.0.0.1", port=args.port)
    finally:
        sched.stop()
    return 0


def _facebook_login_required(runs: list[dict]) -> bool:
    """True if the latest Facebook run (over all cities) hit the login wall."""
    fb = [r for r in runs if r["source"] == "facebook"]
    return bool(fb) and max(fb, key=lambda r: r["finished_at"])["status"] == "login_required"


def _service_reachable(port: int) -> bool:
    import httpx

    try:
        return httpx.get(f"http://127.0.0.1:{port}/api/status", timeout=2).status_code < 500
    except httpx.HTTPError:
        return False


def _cmd_status(args) -> int:
    conn = storage.connect(_db(args))
    try:
        runs = storage.last_runs(conn)
    finally:
        conn.close()
    if not runs:
        print("no scrapes yet")
    for r in runs:
        line = (f"{r['source']:<9} {r['city_slug']:<11} {r['finished_at']:%Y-%m-%d %H:%M}  "
                f"{r['status']:<15} {r['n_seen']} cars")
        if r["error"]:
            line += f"  error: {r['error']}"
        print(line)
    url = f"http://127.0.0.1:{args.port}"
    if _service_reachable(args.port):
        print(f"service: running on {url}")
    else:
        print(f"service: not reachable on {url} (journalctl --user -u auto-deals -n 50)")
    if _facebook_login_required(runs):
        print(LOGIN_HINT)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="autodeals", description="Car ads from Avito and Facebook Marketplace.")
    p.add_argument("--db", type=Path, default=None, help=f"SQLite database (default {config.DB_PATH})")
    p.add_argument("-v", "--verbose", action="store_true", help="log progress")
    sub = p.add_subparsers(dest="cmd", required=True)

    lg = sub.add_parser("login-facebook", help="open a visible browser to log in to Facebook by hand")
    lg.add_argument("--profile-dir", type=Path, default=None, help=f"default {config.PROFILE_DIR}")
    lg.set_defaults(func=_cmd_login)

    s = sub.add_parser("scrape", help="scrape car ads into the database")
    s.add_argument("--source", choices=SOURCES, help="default: avito then facebook")
    s.add_argument("--city", help="a city slug of that source (default: every city)")
    s.set_defaults(func=_cmd_scrape)

    v = sub.add_parser("serve", help="the local page plus the background scheduler")
    v.add_argument("--port", type=int, default=config.PORT)
    v.add_argument("--no-schedule", action="store_true", help="don't scrape automatically")
    v.set_defaults(func=_cmd_serve)

    st = sub.add_parser("status", help="last run per source and city")
    st.add_argument("--port", type=int, default=config.PORT)
    st.set_defaults(func=_cmd_status)

    args = p.parse_args(argv)
    if args.verbose or args.cmd == "serve":
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
