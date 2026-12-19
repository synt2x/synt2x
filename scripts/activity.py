#!/usr/bin/env python3
"""Generate the activity card for the GitHub profile.

Standard library only. Reads the user's public repositories, counts commits
authored by the user on default branches, and renders assets/activity.svg.
Private repositories are intentionally ignored; once a repository is made
public, its commits show up on the next run.
"""

from __future__ import annotations

import argparse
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
WEEKS = 16
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
LEVEL_COLORS = ["#161F29", "#1E5C45", "#2B9A68", "#3DDC84", "#FF8A4C"]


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
    width, height = 1000, 344
    heat_x, heat_y = 516, 114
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
                    f'    <rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="5" fill="#111922" opacity="0.55"/>'
                )
                continue
            count = int(days.get(day, 0))
            color = LEVEL_COLORS[level(count)]
            today_ring = ""
            if day == today:
                today_ring = ' stroke="#F0F6FC" stroke-opacity="0.45" stroke-width="1.5"'
            cells.append(
                f'    <rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="5" fill="{color}"{today_ring}/>'
            )

    month_text = []
    for column, label in month_labels(start_monday, WEEKS):
        x = heat_x + column * pitch
        month_text.append(
            f'    <text x="{x}" y="104" class="mono" font-size="11.5" fill="#8B949E">{label}</text>'
        )

    weekday_text = []
    for row, label in ((0, "Mon"), (2, "Wed"), (4, "Fri")):
        y = heat_y + row * pitch + 15
        weekday_text.append(
            f'    <text x="{heat_x - 12}" y="{y}" text-anchor="end" class="mono" font-size="11" fill="#7D8590">{label}</text>'
        )

    # Legend, centered under the heatmap.
    less_w, more_w = 30, 34
    square = 13
    square_gap = 4
    samples_w = 5 * square + 4 * square_gap
    total_legend = less_w + 10 + samples_w + 10 + more_w
    legend_x = heat_x + (heat_w - total_legend) / 2
    legend_y = heat_y + heat_h + 18
    legend = [
        f'    <text x="{legend_x:.0f}" y="{legend_y + 11}" class="mono" font-size="11" fill="#7D8590">Less</text>',
    ]
    samples_x = legend_x + less_w + 10
    for index, color in enumerate(LEVEL_COLORS):
        x = samples_x + index * (square + square_gap)
        legend.append(
            f'    <rect x="{x:.0f}" y="{legend_y}" width="{square}" height="{square}" rx="3.5" fill="{color}"/>'
        )
    legend.append(
        f'    <text x="{samples_x + samples_w + 10:.0f}" y="{legend_y + 11}" class="mono" font-size="11" fill="#7D8590">More</text>'
    )

    items = [
        ("total_commits", "COMMITS", "url(#valMint)"),
        ("stars", "STARS", "url(#valOrange)"),
        ("longest_streak", "LONGEST STREAK", "url(#valMint)", "d"),
        ("current_streak", "CURRENT STREAK", "url(#valOrange)", "d"),
        ("active_days", "ACTIVE DAYS", "url(#valMint)"),
        ("public_repos", "PUBLIC REPOS", "url(#valOrange)"),
    ]
    metric_svg: list[str] = []
    column_x = [48, 242]
    row_y = [128, 208, 288]
    for index, item in enumerate(items):
        key, label, fill = item[0], item[1], item[2]
        suffix = item[3] if len(item) > 3 else ""
        value = f"{stats[key]}{suffix}"
        x = column_x[index % 2]
        y = row_y[index // 2]
        metric_svg.append(
            f'    <text x="{x}" y="{y}" class="mono" font-size="42" font-weight="800" fill="{fill}" letter-spacing="-1">{value}</text>'
        )
        metric_svg.append(
            f'    <text x="{x + 1}" y="{y + 22}" class="mono" font-size="11" font-weight="600" fill="#8B949E" letter-spacing="1.3">{label}</text>'
        )

    updated = today.isoformat()
    safe_user = html.escape(username)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" role="img" aria-labelledby="activityTitle activityDesc">
  <title id="activityTitle">{safe_user} — activity</title>
  <desc id="activityDesc">{stats["total_commits"]} commits, {stats["stars"]} stars, {stats["active_days"]} active days, {stats["longest_streak"]}-day longest streak, {stats["current_streak"]}-day current streak, {stats["public_repos"]} public repositories.</desc>

  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="{width}" y2="{height}" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#15110E"/>
      <stop offset="0.55" stop-color="#0D1117"/>
      <stop offset="1" stop-color="#0F1B17"/>
    </linearGradient>
    <linearGradient id="valMint" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#F0F6FC"/>
      <stop offset="1" stop-color="#3DDC84"/>
    </linearGradient>
    <linearGradient id="valOrange" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#FDE3C8"/>
      <stop offset="1" stop-color="#FF7A45"/>
    </linearGradient>
    <radialGradient id="glowWarm" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(180 {height}) rotate(90) scale(360 280)">
      <stop offset="0" stop-color="#FF8A4C" stop-opacity="0.20"/>
      <stop offset="1" stop-color="#FF8A4C" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glowMint" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(840 60) rotate(90) scale(330 260)">
      <stop offset="0" stop-color="#3DDC84" stop-opacity="0.16"/>
      <stop offset="1" stop-color="#3DDC84" stop-opacity="0"/>
    </radialGradient>
    <pattern id="dots" width="28" height="28" patternUnits="userSpaceOnUse">
      <circle cx="14" cy="14" r="1.3" fill="#1F2A37"/>
    </pattern>
    <clipPath id="frame">
      <rect width="{width}" height="{height}" rx="22"/>
    </clipPath>
    <style>
      .mono {{ font-family: 'JetBrains Mono', 'Cascadia Code', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace; }}
    </style>
  </defs>

  <g clip-path="url(#frame)">
    <rect width="{width}" height="{height}" fill="url(#bg)"/>
    <rect width="{width}" height="{height}" fill="url(#dots)" opacity="0.55"/>
    <rect width="{width}" height="{height}" fill="url(#glowWarm)"/>
    <rect width="{width}" height="{height}" fill="url(#glowMint)"/>
  </g>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="21.5" stroke="#263241"/>

  <!-- header -->
  <text x="44" y="50" class="mono" font-size="16" font-weight="500"><tspan fill="#3DDC84" font-weight="700">$</tspan><tspan fill="#C9D1D9"> ./activity.sh</tspan></text>
  <text x="{width - 44}" y="50" text-anchor="end" class="mono" font-size="12" fill="#7D8590">updated {updated}</text>
  <path d="M44 68H{width - 44}" stroke="#1F2A37"/>

  <!-- key metrics -->
{chr(10).join(metric_svg)}

  <path d="M462 90V308" stroke="#1F2A37"/>

  <!-- commit calendar: {WEEKS} weeks -->
{chr(10).join(month_text)}
{chr(10).join(weekday_text)}
  <g>
{chr(10).join(cells)}
  </g>
{chr(10).join(legend)}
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
