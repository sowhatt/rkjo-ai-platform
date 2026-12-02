"""Run the Beninese news editor once and print the drafts it prepared.

Meant for a daily cron (Railway cron service, GitHub schedule, crontab)::

    RKJO_AGENT_DOMAINS=education,newsroom RKJO_NEWSROOM_TENANT=jo \\
        python scripts/newsroom_digest.py --hours 24 --topics 4

Nothing is published: drafts wait for approval at
``POST /newsroom/drafts/{id}/approve``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from uuid import uuid4


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tenant", default=os.getenv("RKJO_NEWSROOM_TENANT", ""))
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--topics", type=int, default=4)
    parser.add_argument("--video-wait", type=int, default=20, help="Minutes to wait for avatar videos (0 = don't wait).")
    parser.add_argument("--focus", default="", help="Optional theme, e.g. 'économie' or 'sport'.")
    args = parser.parse_args(argv)
    if not args.tenant:
        parser.error("--tenant or RKJO_NEWSROOM_TENANT is required.")

    from rkjo_kernel.harness.factory import open_agent_runner
    from rkjo_kernel.mission.execution_context import ExecutionContext
    from rkjo_newsroom.agents import AGENT_NAME

    request = (
        f"Prépare le point d'actualité béninoise des dernières {args.hours} heures : "
        f"{args.topics} sujets maximum, un brouillon Facebook et un brouillon TikTok par sujet."
    )
    if args.focus:
        request += f" Thème prioritaire : {args.focus}."
    with open_agent_runner() as runner:
        if AGENT_NAME not in runner.catalog:
            print("benin_news_editor is not enabled: add 'newsroom' to RKJO_AGENT_DOMAINS.", file=sys.stderr)
            return 2
        result = runner.run(
            AGENT_NAME,
            request,
            context=ExecutionContext(mission_id=f"newsroom-{uuid4()}", tenant_id=args.tenant, user_id="newsroom-cron"),
            metadata={"requested_by": "newsroom-cron"},
        )
    videos = _wait_for_videos(args.tenant, minutes=args.video_wait) if result.succeeded else []
    print(json.dumps({"status": result.status, "videos": videos, "run_id": result.run_id, "output": result.output,
                      "error": result.error, "usage": result.usage}, ensure_ascii=False, indent=2))
    return 0 if result.succeeded else 1


def _wait_for_videos(tenant: str, *, minutes: int) -> list[dict]:
    """Poll the avatar provider so the videos are ready when the human reviews."""
    import time

    from rkjo_newsroom.agents import build_newsroom

    database_url = os.getenv("RKJO_DATABASE_URL") or os.getenv("DATABASE_URL")
    _, service = build_newsroom(database_url)
    deadline = time.monotonic() + minutes * 60
    drafts = service.refresh_pending_videos(tenant_id=tenant)
    while any(d.video_status == "rendering" for d in drafts) and time.monotonic() < deadline:
        time.sleep(30)
        drafts = service.refresh_pending_videos(tenant_id=tenant)
    return [{"draft_id": d.draft_id, "video_status": d.video_status, "error": d.video_error} for d in drafts]


if __name__ == "__main__":
    raise SystemExit(main())
