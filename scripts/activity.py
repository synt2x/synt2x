#!/usr/bin/env python3
"""Generate the activity card for the GitHub profile.

Standard library only. Reads the user's public repositories, counts commits
authored by the user on default branches, and renders assets/activity.svg in
the RustonOS glass/sunset style. Private repositories are intentionally
ignored; once a repository is made public, its commits show up on the next run.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

API_ROOT = os.environ.get("GITHUB_API_URL", "https://api.github.com")
USER_AGENT = "synt2x-activity-card"
# Commits in these repositories are authored in UTC+3; use that for day buckets.
TZ = timezone(timedelta(hours=3))
ROOT = Path(__file__).resolve().parent.parent
WALLPAPER = ROOT / "assets" / "rustonos" / "sunset-card.jpg"
WEEKS = 16
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
LEVEL_COLORS = ["#ffffff12", "#6E4A48", "#C27653", "#FFA476", "#FFE5A6"]


def log(message: str) -> None:
    print(message, flush=True)


def request_json(url: str, token: str):
    def get(auth: str):
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if auth:
            headers["Authorization"] = f"Bearer {auth}"
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    if not token:
        return get("")
    try:
        return get(token)
    except urllib.error.HTTPError as error:
        if error.code not in (401, 403):
            raise
        # Installation tokens and missing scopes must not break public reads.
        return get("")


def fetch_repos(api_root: str, token: str, username: str) -> list[dict]:
    repos: list[dict] = []
    page = 1
    while True:
        # /users/{username}/repos only exposes public repositories, even when
        # the request is authenticated as the owner.
        url = (
            f"{api_root}/users/{urllib.parse.quote(username)}/repos"
            f"?type=owner&per_page=100&page={page}"
        )
        batch = request_json(url, token)
        if not isinstance(batch, list) or not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return [repo for repo in repos if not repo.get("fork")]


def fetch_commit_days(api_root: str, token: str, login: str, repos: list[dict]) -> Counter:
    days: Counter = Counter()
    for repo in repos:
        full_name = repo["full_name"]
        page = 1
        while True:
            query = urllib.parse.urlencode({"per_page": 100, "page": page})
            try:
                batch = request_json(f"{api_root}/repos/{full_name}/commits?{query}", token)
            except urllib.error.HTTPError as error:
                # 409 = empty repository, 422 = bad query.
                if error.code in (409, 422):
                    break
                raise
            if not isinstance(batch, list) or not batch:
                break
            for item in batch:
                # Filter locally: the REST author= filter misses commits made with
                # the GitHub noreply address, so it is not reliable here.
                author = item.get("author") or {}
                if (author.get("login") or "").lower() != login.lower():
                    continue
                raw = item["commit"]["author"]["date"]
                moment = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(TZ)
                days[moment.date()] += 1
            if len(batch) < 100:
                break
            page += 1
    return days


def streaks(days: Counter, today: date) -> tuple[int, int]:
    cursor = today if days.get(today, 0) else today - timedelta(days=1)
    current = 0
    while days.get(cursor, 0) > 0:
        current += 1
        cursor -= timedelta(days=1)

    longest = 0
    run = 0
    previous: date | None = None
    for day in sorted(days):
        if days[day] <= 0:
            continue
        if previous is not None and (day - previous).days == 1:
            run += 1
        else:
            run = 1
        longest = max(longest, run)
        previous = day
    return current, longest


def level(count: int) -> int:
    if count <= 0:
        return 0
    if count < 5:
        return 1
    if count < 15:
        return 2
    if count < 30:
        return 3
    return 4


def month_labels(start_monday: date, weeks: int) -> list[tuple[int, str]]:
    labels: list[tuple[int, str]] = []
    seen: set[int] = set()
    for column in range(weeks):
        monday = start_monday + timedelta(weeks=column)
        sunday = monday + timedelta(days=6)
        label: str | None = None
        if column == 0:
            month = sunday.month
            seen.add(month)
            label = MONTHS[month - 1]
        for offset in range(7):
            day = monday + timedelta(days=offset)
            if day.day == 1 and day.month not in seen:
                seen.add(day.month)
                label = MONTHS[day.month - 1]
                break
        if label:
            labels.append((column, label))
    return labels


def metrics(days: Counter, repos: list[dict], today: date) -> dict:
    total_commits = sum(days.values())
    active_days = sum(1 for count in days.values() if count > 0)
    current_streak, longest_streak = streaks(days, today)
    return {
        "total_commits": total_commits,
        "stars": sum(int(repo.get("stargazers_count") or 0) for repo in repos),
        "active_days": active_days,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "public_repos": len(repos),
    }


def render_svg(days: Counter, stats: dict, today: date, username: str) -> str:
    width, height = 1000, 380
    if not WALLPAPER.exists():
        raise FileNotFoundError(f"wallpaper not found: {WALLPAPER}")
    wallpaper = "data:image/jpeg;base64," + base64.b64encode(WALLPAPER.read_bytes()).decode("ascii")

    heat_x, heat_y = 538, 142
    cell, gap, pitch = 22, 4, 26
    heat_w = WEEKS * pitch - gap
    heat_h = 7 * pitch - gap

    # Calendar grid: 16 full weeks ending with the week that contains today.
    current_monday = today - timedelta(days=today.weekday())
    start_monday = current_monday - timedelta(weeks=WEEKS - 1)

    cells: list[str] = []
    for column in range(WEEKS):
        for row in range(7):
            day = start_monday + timedelta(weeks=column, days=row)
            x = heat_x + column * pitch
            y = heat_y + row * pitch
            if day > today:
                cells.append(
                    f'    <rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="5" fill="#ffffff" fill-opacity="0.04"/>'
                )
                continue
            count = int(days.get(day, 0))
            color = LEVEL_COLORS[level(count)]
            today_ring = ""
            if day == today:
                today_ring = ' stroke="#ffffff" stroke-opacity="0.8" stroke-width="1.5"'
            cells.append(
                f'    <rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="5" fill="{color}"{today_ring}/>'
            )

    month_text = []
    for column, label in month_labels(start_monday, WEEKS):
        x = heat_x + column * pitch
        month_text.append(
            f'    <text x="{x}" y="134" class="ui" font-size="10.5" font-weight="500" fill="#C5C1CB" fill-opacity="0.72">{label}</text>'
        )

    weekday_text = []
    for row, label in ((0, "Mon"), (2, "Wed"), (4, "Fri")):
        y = heat_y + row * pitch + 15
        weekday_text.append(
            f'    <text x="{heat_x - 12}" y="{y}" text-anchor="end" class="ui" font-size="10.5" font-weight="500" fill="#C5C1CB" fill-opacity="0.66">{label}</text>'
        )

    # Legend, centered under the heatmap.
    less_w, more_w = 26, 30
    square = 12
    square_gap = 4
    samples_w = 5 * square + 4 * square_gap
    total_legend = less_w + 10 + samples_w + 10 + more_w
    legend_x = heat_x + (heat_w - total_legend) / 2
    legend_y = heat_y + heat_h + 12
    legend = [
        f'    <text x="{legend_x:.0f}" y="{legend_y + 10}" class="ui" font-size="10.5" font-weight="500" fill="#C5C1CB" fill-opacity="0.7">Less</text>',
    ]
    samples_x = legend_x + less_w + 10
    for index, color in enumerate(LEVEL_COLORS):
        x = samples_x + index * (square + square_gap)
        legend.append(
            f'    <rect x="{x:.0f}" y="{legend_y}" width="{square}" height="{square}" rx="3.5" fill="{color}"/>'
        )
    legend.append(
        f'    <text x="{samples_x + samples_w + 10:.0f}" y="{legend_y + 10}" class="ui" font-size="10.5" font-weight="500" fill="#C5C1CB" fill-opacity="0.7">More</text>'
    )

    items = [
        ("total_commits", "COMMITS", "url(#valPeach)"),
        ("stars", "STARS", "url(#valCoral)"),
        ("longest_streak", "LONGEST STREAK", "url(#valPeach)", "d"),
        ("current_streak", "CURRENT STREAK", "url(#valCoral)", "d"),
        ("active_days", "ACTIVE DAYS", "url(#valPeach)"),
        ("public_repos", "PUBLIC REPOS", "url(#valCoral)"),
    ]
    metric_svg: list[str] = []
    column_x = [48, 242]
    row_y = [150, 220, 290]
    for index, item in enumerate(items):
        key, label, fill = item[0], item[1], item[2]
        suffix = item[3] if len(item) > 3 else ""
        value = f"{stats[key]}{suffix}"
        x = column_x[index % 2]
        y = row_y[index // 2]
        metric_svg.append(
            f'    <text x="{x}" y="{y}" class="ui" font-size="42" font-weight="680" fill="{fill}" letter-spacing="-1.2" filter="url(#numGlow)">{value}</text>'
        )
        metric_svg.append(
            f'    <text x="{x + 1}" y="{y + 21}" class="ui" font-size="10.5" font-weight="650" fill="#C5C1CB" fill-opacity="0.74" letter-spacing="1.25">{label}</text>'
        )

    updated = today.isoformat()
    safe_user = html.escape(username)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" role="img" aria-labelledby="activityTitle activityDesc">
  <title id="activityTitle">{safe_user} — activity</title>
  <desc id="activityDesc">{stats["total_commits"]} commits, {stats["stars"]} stars, {stats["active_days"]} active days, {stats["longest_streak"]}-day longest streak, {stats["current_streak"]}-day current streak, {stats["public_repos"]} public repositories.</desc>

  <defs>
    <image id="wall" width="{width}" height="{height}" href="{wallpaper}"/>
    <linearGradient id="valPeach" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#FFE5A6"/>
      <stop offset="0.52" stop-color="#FFA571"/>
      <stop offset="1" stop-color="#FF8459"/>
    </linearGradient>
    <linearGradient id="valCoral" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#FFB37E"/>
      <stop offset="1" stop-color="#FF633A"/>
    </linearGradient>
    <linearGradient id="shine" x2="0.75" y2="1">
      <stop stop-color="#FFE5A6"/><stop offset="0.52" stop-color="#FFA571"/><stop offset="1" stop-color="#FF633A"/>
    </linearGradient>
    <g id="star">
      <g fill="url(#shine)">
        <path d="M31 7 Q33 7 34 12 C38 28 41 30 55 34 Q62 36 55 38 C40 42 38 45 34 60 Q32 68 30 60 C26 45 23 42 8 38 Q1 36 8 34 C23 30 26 27 30 11 Q30 8 31 7"/>
        <path d="M57 0Q59 11 70 13Q59 15 57 26Q55 15 44 13Q55 11 57 0M59 44Q60 51 68 53Q60 54 59 62Q57 54 50 53Q57 51 59 44"/>
      </g>
    </g>
    <filter id="glassBlur" x="-20%" y="-20%" width="140%" height="140%">
      <feGaussianBlur stdDeviation="16"/>
    </filter>
    <filter id="numGlow" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="7" result="b"/>
      <feMerge>
        <feMergeNode in="b"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
    <clipPath id="frame">
      <rect width="{width}" height="{height}" rx="21"/>
    </clipPath>
    <clipPath id="barClip">
      <path d="M21 0H979A21 21 0 0 1 1000 21V36H0V21A21 21 0 0 1 21 0Z"/>
    </clipPath>
    <clipPath id="winClip">
      <rect x="24" y="54" width="952" height="302" rx="21"/>
    </clipPath>
    <style>
      .ui {{ font-family: Inter, 'Segoe UI', system-ui, -apple-system, Arial, sans-serif; }}
    </style>
  </defs>

  <!-- wallpaper -->
  <g clip-path="url(#frame)">
    <use href="#wall"/>
    <rect width="{width}" height="{height}" fill="#1a1424" fill-opacity="0.10"/>
  </g>

  <!-- RustonOS top bar -->
  <g clip-path="url(#barClip)">
    <use href="#wall" filter="url(#glassBlur)"/>
    <rect width="{width}" height="36" fill="#211C2B" fill-opacity="0.62"/>
  </g>
  <path d="M0 36.5H{width}" stroke="#ffffff" stroke-opacity="0.10"/>
  <g transform="translate(18 11) scale(0.53)" fill="#FFAB7D">
    <path d="M6 13Q7 6 16 6T26 13L31 17L31 21L26 17L29 23L26 23L22 18L23 24H20L18 19H14L12 24H9L10 18L6 23H3L6 17L1 21V17Z"/>
    <path d="M9 13Q-2 11 3 1L5 6L10 4L7 9L11 10M23 13Q34 11 29 1L27 6L22 4L25 9L21 10"/>
    <circle cx="12.5" cy="12" r="1.6" fill="#33252a"/>
    <circle cx="19.5" cy="12" r="1.6" fill="#33252a"/>
  </g>
  <text x="42" y="22.5" class="ui" font-size="12.5" font-weight="700" fill="#FFFFFF" letter-spacing="-0.2">synt2x</text>
  <path d="M94 11V25" stroke="#ffffff" stroke-opacity="0.22"/>
  <text x="103" y="22.5" class="ui" font-size="11.5" font-weight="500" fill="#C5C1CB" fill-opacity="0.86">RustonOS · activity</text>
  <text x="500" y="22.5" text-anchor="middle" class="ui" font-size="11.5" font-weight="500" fill="#C5C1CB" fill-opacity="0.72">updated <tspan fill="#FFFFFF" fill-opacity="0.92" font-weight="650">{updated}</tspan></text>
  <g stroke="#FFFFFF" stroke-opacity="0.88" stroke-width="1.5" stroke-linecap="round" fill="none">
    <g transform="translate(904 10)">
      <path d="M1.5 6.2a9 9 0 0 1 13 0"/>
      <path d="M4.1 8.8a5.3 5.3 0 0 1 7.8 0"/>
      <circle cx="8" cy="12" r="1.1" fill="#FFFFFF" stroke="none"/>
    </g>
    <g transform="translate(930 11)">
      <rect x="0" y="0.5" width="17" height="10" rx="2.5" stroke-opacity="0.8"/>
      <path d="M19.5 4v3" stroke-opacity="0.7"/>
      <rect x="2.4" y="3" width="9.5" height="5" rx="1" fill="#FFFFFF" stroke="none"/>
    </g>
    <g transform="translate(960 10)">
      <path d="M4 8a5 5 0 0 1 10 0c0 5 2 6.5 2 6.5H2S4 13 4 8Z" stroke-linejoin="round"/>
      <path d="M7.3 17.5a2 2 0 0 0 3.4 0"/>
    </g>
  </g>
  <circle cx="973" cy="12" r="2.2" fill="#FFA36F"/>

  <!-- glass window -->
  <g clip-path="url(#winClip)">
    <use href="#wall" filter="url(#glassBlur)"/>
    <rect x="24" y="54" width="952" height="302" fill="#211E28" fill-opacity="0.79"/>
  </g>
  <rect x="24.5" y="54.5" width="951" height="301" rx="20.5" fill="none" stroke="#FFFFFF" stroke-opacity="0.22"/>
  <path d="M24 96.5H976" stroke="#FFFFFF" stroke-opacity="0.12"/>

  <!-- titlebar -->
  <use href="#star" transform="translate(44 65) scale(0.31)"/>
  <text x="73" y="79.5" class="ui" font-size="13.5" font-weight="650" fill="#FFFFFF" letter-spacing="-0.1">Activity</text>
  <g stroke="#FFFFFF" stroke-opacity="0.86" stroke-width="1.5" stroke-linecap="round">
    <path d="M886 75H898"/>
    <rect x="916" y="69" width="12" height="12" rx="1.8" fill="none"/>
    <path d="M946 69L958 81M958 69L946 81"/>
  </g>

  <!-- key metrics -->
{chr(10).join(metric_svg)}

  <path d="M472 118V338" stroke="#FFFFFF" stroke-opacity="0.12"/>

  <!-- commit calendar: {WEEKS} weeks -->
  <text x="{heat_x}" y="114" class="ui" font-size="10" font-weight="650" fill="#FFA476" fill-opacity="0.94" letter-spacing="1.25">COMMITS · LAST {WEEKS} WEEKS</text>
{chr(10).join(month_text)}
{chr(10).join(weekday_text)}
  <g>
{chr(10).join(cells)}
  </g>
{chr(10).join(legend)}

  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="20.5" stroke="#FFFFFF" stroke-opacity="0.28"/>
</svg>
'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", default="synt2x")
    parser.add_argument("--out", default="assets/activity.svg")
    parser.add_argument("--token", default=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "")
    parser.add_argument("--today", help="Override today's date (YYYY-MM-DD), handy for testing.")
    args = parser.parse_args()

    token = args.token.strip()
    api_root = API_ROOT.rstrip("/")
    try:
        profile = request_json(f"{api_root}/users/{urllib.parse.quote(args.username)}", token)
    except urllib.error.HTTPError as error:
        log(f"error: cannot read GitHub profile {args.username!r}: HTTP {error.code} {error.reason}")
        return 1
    if not profile.get("login"):
        log(f"error: GitHub user {args.username!r} not found")
        return 1

    repos = fetch_repos(api_root, token, args.username)
    days = fetch_commit_days(api_root, token, args.username, repos)
    today = date.fromisoformat(args.today) if args.today else datetime.now(TZ).date()
    stats = metrics(days, repos, today)
    svg = render_svg(days, stats, today, args.username)

    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(svg, encoding="utf-8", newline="\n")
    log(
        f"activity: {stats['total_commits']} commits, {stats['stars']} stars, "
        f"{stats['active_days']} active days, longest {stats['longest_streak']}d, "
        f"current {stats['current_streak']}d, {stats['public_repos']} public repos "
        f"-> {output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
