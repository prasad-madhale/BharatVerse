"""
When an article goes live: on its `date` in India, unless withdrawn -- the same rule as the articles read policy in
backend/database/schema.sql, which uses `ist_today()` there too.
"""

import re
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")  # India has one time zone and no daylight saving
PUBLISHED = "published"
WITHDRAWN = "withdrawn"


def ist_today(now: datetime | None = None) -> date:
    """Today's date in India."""
    return (now or datetime.now(timezone.utc)).astimezone(IST).date()


def article_id(day: date, sequence: int) -> str:
    """The id of the `sequence`-th article dated `day`: art_YYYYMMDD_NNN."""
    return f"art_{day:%Y%m%d}_{sequence:03d}"


def next_sequence(schedule: list[dict], day: date) -> int:
    """One past the highest NNN among `day`'s ids in `schedule`, whatever their status."""
    pattern = re.compile(rf"art_{day:%Y%m%d}_(\d+)")
    used = [int(match.group(1)) for row in schedule if (match := pattern.fullmatch(row["id"]))]
    return max(used, default=0) + 1
