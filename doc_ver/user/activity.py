from collections import Counter
from datetime import timedelta

from django.db.models import Count
from django.db.models.functions import TruncDate
from django.utils import timezone


def summary(account):
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(account.timezone)
    today = timezone.localdate(timezone=zone)
    counts = Counter(dict(account.activity_set.annotate(day=TruncDate("created", tzinfo=zone)).values("day")
                          .annotate(n=Count("pk")).values_list("day", "n")))
    previous, longest, run = None, 0, 0
    for day in sorted(counts):
        run = run + 1 if previous == day - timedelta(days=1) else 1
        longest = max(longest, run)
        previous = day
    current = run if previous in (today, today - timedelta(days=1)) else 0
    start = today - timedelta(days=today.weekday() + 52 * 7)
    days = [(start + timedelta(days=i)) for i in range((today-start).days+1)]
    week = today - timedelta(days=today.weekday())
    return {"current": current, "longest": longest, "total": sum(counts.values()), "daily": counts[today],
            "weekly": sum(n for d,n in counts.items() if week <= d <= today),
            "monthly": sum(n for d,n in counts.items() if (d.year,d.month) == (today.year,today.month)),
            "yearly": sum(n for d,n in counts.items() if d.year == today.year),
            "heatmap": [(d,counts[d],min(4,counts[d])) for d in days],
            "recent": account.activity_set.select_related("repository").order_by("-created")[:25]}
