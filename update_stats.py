#!/usr/bin/env python3
"""Collect public GitHub repository stats and write data/stats.json."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_ROOT = "https://api.github.com"
USERNAME = os.environ.get("GITHUB_USERNAME", "pecallan")
OUTPUT_PATH = Path(__file__).resolve().parents[1] / "data" / "stats.json"
PAGE_SIZE = 100
UTC = timezone.utc


def get_json(url: str) -> object:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "portfolio-public-stats-updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API returned HTTP {error.code} for {url}: {detail}") from error
    except URLError as error:
        raise RuntimeError(f"Could not reach the GitHub API for {url}: {error.reason}") from error
    except json.JSONDecodeError as error:
        raise RuntimeError(f"GitHub API returned invalid JSON for {url}") from error


def fetch_public_repositories() -> list[dict]:
    repositories = []
    page = 1
    while True:
        query = urlencode({"type": "public", "sort": "updated", "per_page": PAGE_SIZE, "page": page})
        url = f"{API_ROOT}/users/{USERNAME}/repos?{query}"
        result = get_json(url)
        if not isinstance(result, list):
            raise RuntimeError(f"Expected a repository list from GitHub for {USERNAME}")
        repositories.extend(repo for repo in result if isinstance(repo, dict))
        if len(result) < PAGE_SIZE:
            return repositories
        page += 1


def parse_github_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def collect_languages(repositories: list[dict]) -> list[dict]:
    totals: dict[str, int] = {}
    for repository in repositories:
        languages_url = repository.get("languages_url")
        if not languages_url:
            continue
        languages = get_json(languages_url)
        if not isinstance(languages, dict):
            raise RuntimeError(f"Expected language byte counts for {repository.get('full_name', 'a repository')}")
        for language, byte_count in languages.items():
            if isinstance(language, str) and isinstance(byte_count, int):
                totals[language] = totals.get(language, 0) + byte_count
    return [
        {"name": name, "bytes": byte_count}
        for name, byte_count in sorted(totals.items(), key=lambda item: (-item[1], item[0].lower()))
    ]


def collect_daily_commits(repositories: list[dict], now: datetime) -> list[dict]:
    today = now.date()
    first_day = today - timedelta(days=29)
    since = datetime(first_day.year, first_day.month, first_day.day, tzinfo=UTC).isoformat().replace("+00:00", "Z")
    daily_totals = {
        (first_day + timedelta(days=offset)).isoformat(): 0
        for offset in range(30)
    }
    seen_shas: set[str] = set()

    for repository in repositories:
        owner = repository.get("owner", {}).get("login")
        name = repository.get("name")
        if not owner or not name:
            continue

        page = 1
        while True:
            query = urlencode({
                "author": USERNAME,
                "since": since,
                "per_page": PAGE_SIZE,
                "page": page,
            })
            url = f"{API_ROOT}/repos/{owner}/{name}/commits?{query}"
            result = get_json(url)
            if not isinstance(result, list):
                raise RuntimeError(f"Expected a commit list for {owner}/{name}")

            for commit in result:
                if not isinstance(commit, dict):
                    continue
                sha = commit.get("sha")
                details = commit.get("commit", {})
                committer = details.get("committer") or {}
                author = details.get("author") or {}
                date_value = committer.get("date") or author.get("date")
                if not sha or sha in seen_shas or not date_value:
                    continue
                seen_shas.add(sha)
                try:
                    commit_day = parse_github_datetime(date_value).date().isoformat()
                except (TypeError, ValueError):
                    continue
                if commit_day in daily_totals:
                    daily_totals[commit_day] += 1

            if len(result) < PAGE_SIZE:
                break
            page += 1

    return [{"date": date, "count": count} for date, count in daily_totals.items()]


def latest_project(repositories: list[dict], today) -> dict | None:
    projects = [repo for repo in repositories if not repo.get("fork")]
    candidates = projects or repositories
    candidates = [repo for repo in candidates if repo.get("updated_at")]
    if not candidates:
        return None

    project = max(candidates, key=lambda repo: repo["updated_at"])
    updated = parse_github_datetime(project["updated_at"])
    return {
        "name": project.get("name") or project.get("full_name") or "Unnamed project",
        "url": project.get("html_url"),
        "updated_at": updated.isoformat().replace("+00:00", "Z"),
        "days_ago": max(0, (today - updated.date()).days),
    }


def build_stats(now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    repositories = fetch_public_repositories()
    daily_commits = collect_daily_commits(repositories, now)
    return {
        "updated_at": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "public_repos": len(repositories),
        "languages": collect_languages(repositories),
        "commits_30d": sum(day["count"] for day in daily_commits),
        "daily_commits": daily_commits,
        "latest_project": latest_project(repositories, now.date()),
    }


def main() -> int:
    try:
        stats = build_stats()
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT_PATH.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    except (OSError, RuntimeError) as error:
        print(f"Unable to update GitHub stats: {error}", file=sys.stderr)
        return 1

    print(f"Wrote public GitHub stats to {OUTPUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
