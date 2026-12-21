#!/usr/bin/env python3
"""Generate the activity card for the GitHub profile.

Standard library only. Reads the user's public repositories, counts commits
authored by the user on default branches, and renders assets/activity.svg as
a frosted-glass card in a warm palette. Private repositories are intentionally
ignored; once a repository is made public, its commits show up on the next run.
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


def render_svg(stats: dict, today: date, username: str) -> str:
    width, height = 1000, 210

    items = [
        ("total_commits", "COMMITS", "url(#valPeach)"),
        ("stars", "STARS", "url(#valCoral)"),
        ("longest_streak", "LONGEST STREAK", "url(#valPeach)", "d"),
        ("current_streak", "CURRENT STREAK", "url(#valCoral)", "d"),
        ("active_days", "ACTIVE DAYS", "url(#valPeach)"),
        ("public_repos", "PUBLIC REPOS", "url(#valCoral)"),
    ]
    centers = [117, 270, 423, 577, 730, 883]
    separators = [193, 347, 500, 653, 807]
    value_y, label_y = 140, 161

    metric_svg: list[str] = []
    for index, item in enumerate(items):
        key, label, fill = item[0], item[1], item[2]
        suffix = item[3] if len(item) > 3 else ""
        value = f"{stats[key]}{suffix}"
        x = centers[index]
        metric_svg.append(
            f'  <text x="{x}" y="{value_y}" text-anchor="middle" class="ui" font-size="42" font-weight="680" fill="{fill}" letter-spacing="-1.2" filter="url(#numGlow)">{value}</text>'
        )
        metric_svg.append(
            f'  <text x="{x}" y="{label_y}" text-anchor="middle" class="ui" font-size="10.5" font-weight="650" fill="#C5C1CB" fill-opacity="0.74" letter-spacing="1.25">{label}</text>'
        )

    separator_svg = [
        f'  <path d="M{x} 92V168" stroke="#FFFFFF" stroke-opacity="0.11"/>' for x in separators
    ]

    snow_items = [
        (24, 22, 0.95, 8, 0.52),
        (22, 178, 0.82, 24, 0.42),
        (170, 22, 0.55, 30, 0.36),
        (332, 21, 0.48, 12, 0.34),
        (500, 22, 0.55, 20, 0.36),
        (678, 22, 0.5, 10, 0.34),
        (976, 178, 0.92, 14, 0.47),
        (972, 86, 0.56, 12, 0.34),
        (686, 190, 0.55, 18, 0.32),
        (450, 190, 0.52, 6, 0.3),
        (252, 190, 0.46, 22, 0.28),
        (522, 138, 0.6, 16, 0.24),
        (124, 76, 0.45, 26, 0.26),
        (862, 76, 0.44, 10, 0.26),
    ]
    snow_svg = ['  <g stroke="#F4F8FF" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round">']
    for x, y, scale, rotation, opacity in snow_items:
        snow_svg.append(
            f'    <use href="#flake" transform="translate({x} {y}) scale({scale}) rotate({rotation})" opacity="{opacity}"/>'
        )
    snow_svg.append('  </g>')
    snow_dots = [
        (136, 36, 1.4, 0.4),
        (240, 90, 1.2, 0.3),
        (394, 38, 1.3, 0.35),
        (520, 72, 1.2, 0.3),
        (630, 36, 1.3, 0.35),
        (770, 74, 1.2, 0.3),
        (842, 182, 1.4, 0.3),
        (956, 132, 1.2, 0.35),
        (118, 184, 1.3, 0.32),
        (706, 98, 1.2, 0.28),
        (472, 116, 1.2, 0.25),
    ]
    snow_svg.append('  <g fill="#F4F8FF">')
    for x, y, radius, opacity in snow_dots:
        snow_svg.append(f'    <circle cx="{x}" cy="{y}" r="{radius}" opacity="{opacity}"/>')
    snow_svg.append('  </g>')

    updated = today.isoformat()
    safe_user = html.escape(username)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" role="img" aria-labelledby="activityTitle activityDesc">
  <title id="activityTitle">{safe_user} — activity</title>
  <desc id="activityDesc">{stats["total_commits"]} commits, {stats["stars"]} stars, {stats["longest_streak"]}-day longest streak, {stats["current_streak"]}-day current streak, {stats["active_days"]} active days, {stats["public_repos"]} public repositories.</desc>

  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="{width}" y2="{height}" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#211A2B"/>
      <stop offset="0.38" stop-color="#2C1F31"/>
      <stop offset="0.6" stop-color="#28202F"/>
      <stop offset="1" stop-color="#1F1A2C"/>
    </linearGradient>
    <radialGradient id="glowWarm" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(90 16) rotate(90) scale(430 240)">
      <stop offset="0" stop-color="#FF9C66" stop-opacity="0.66"/>
      <stop offset="0.42" stop-color="#FF7A52" stop-opacity="0.27"/>
      <stop offset="0.75" stop-color="#FF7A52" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glowViolet" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(918 36) rotate(90) scale(360 220)">
      <stop offset="0" stop-color="#A570FF" stop-opacity="0.40"/>
      <stop offset="0.72" stop-color="#A570FF" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glowCyan" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(820 {height}) rotate(90) scale(280 170)">
      <stop offset="0" stop-color="#72D9FF" stop-opacity="0.20"/>
      <stop offset="0.7" stop-color="#72D9FF" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glowCoral" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(470 {height}) rotate(90) scale(330 160)">
      <stop offset="0" stop-color="#FF633A" stop-opacity="0.24"/>
      <stop offset="0.7" stop-color="#FF633A" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="glass" x1="16" y1="14" x2="984" y2="196" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#342A40" stop-opacity="0.62"/>
      <stop offset="1" stop-color="#1B1625" stop-opacity="0.64"/>
    </linearGradient>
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
    <g id="flake">
      <path d="M0 -10V10M-8.66 -5 8.66 5M8.66 -5 -8.66 5"/>
      <path d="M0 -6.2 -2.3 -8.5M0 -6.2 2.3 -8.5M0 6.2 -2.3 8.5M0 6.2 2.3 8.5"/>
      <path d="M0 -6.2 -2.3 -8.5M0 -6.2 2.3 -8.5M0 6.2 -2.3 8.5M0 6.2 2.3 8.5" transform="rotate(60)"/>
      <path d="M0 -6.2 -2.3 -8.5M0 -6.2 2.3 -8.5M0 6.2 -2.3 8.5M0 6.2 2.3 8.5" transform="rotate(120)"/>
    </g>
    <pattern id="dots" width="26" height="26" patternUnits="userSpaceOnUse">
      <circle cx="13" cy="13" r="1" fill="#FFFFFF"/>
    </pattern>
    <filter id="numGlow" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="7" result="b"/>
      <feMerge>
        <feMergeNode in="b"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
    <clipPath id="frame">
      <rect width="{width}" height="{height}" rx="24"/>
    </clipPath>
    <style>
      .ui {{ font-family: Inter, 'Segoe UI', system-ui, -apple-system, Arial, sans-serif; }}
    </style>
  </defs>

  <!-- abstract warm gradient backdrop -->
  <g clip-path="url(#frame)">
    <rect width="{width}" height="{height}" fill="url(#bg)"/>
    <rect width="{width}" height="{height}" fill="url(#glowWarm)"/>
    <rect width="{width}" height="{height}" fill="url(#glowViolet)"/>
    <rect width="{width}" height="{height}" fill="url(#glowCyan)"/>
    <rect width="{width}" height="{height}" fill="url(#glowCoral)"/>
    <rect width="{width}" height="{height}" fill="url(#dots)" opacity="0.14"/>
  </g>

  <!-- frosted glass panel -->
  <rect x="16" y="14" width="968" height="182" rx="24" fill="url(#glass)" stroke="#FFFFFF" stroke-opacity="0.20"/>
  <path d="M40 64H960" stroke="#FFFFFF" stroke-opacity="0.10"/>

  <!-- header -->
  <use href="#star" transform="translate(40 30) scale(0.28)"/>
  <text x="71" y="45.5" class="ui" font-size="14" font-weight="650" fill="#FFFFFF" letter-spacing="-0.1">Activity</text>
  <text x="960" y="45.5" text-anchor="end" class="ui" font-size="11.5" font-weight="500" fill="#C5C1CB" fill-opacity="0.72">updated <tspan fill="#FFFFFF" fill-opacity="0.92" font-weight="650">{updated}</tspan></text>

  <!-- key metrics -->
{chr(10).join(separator_svg)}
{chr(10).join(metric_svg)}

  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="23.5" stroke="#FFFFFF" stroke-opacity="0.24"/>

  <!-- snowflakes -->
{chr(10).join(snow_svg)}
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
    svg = render_svg(stats, today, args.username)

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
