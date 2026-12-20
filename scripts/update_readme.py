#!/usr/bin/env python3
"""Rewrite the auto-generated sections of README.md with real data from GitHub.

Sections are delimited by HTML comments, e.g.
    <!--START:LANGUAGES-->  ...  <!--END:LANGUAGES-->

Environment variables
    GITHUB_TOKEN   token provided by GitHub Actions (public data + GraphQL)
    GH_PAT         optional personal access token with `repo` scope; when set,
                   private repositories are included in the language totals and
                   activity numbers (their names are never written to the README)
    GH_USER        GitHub username (defaults to the repository owner)
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"
USER = os.environ.get("GH_USER") or os.environ.get("GITHUB_REPOSITORY_OWNER") or "IngGMunoz"
PAT = os.environ.get("GH_PAT", "").strip()
TOKEN = PAT or os.environ.get("GITHUB_TOKEN", "").strip()
README = os.environ.get("README_PATH", "README.md")

TOP_LANGUAGES = 8          # how many languages to show
RECENT_REPOS = 6           # how many repositories in "Recently updated"
BAR_WIDTH = 24             # characters in each language bar
IGNORED_LANGUAGES = {"Procfile", "Batchfile", "Makefile"}   # build noise
BOGOTA = dt.timezone(dt.timedelta(hours=-5))
# GitHub language name -> skillicons.dev id (languages without an icon are skipped in the icon row)
ICONS = {"Python": "py", "TypeScript": "ts", "JavaScript": "js", "PHP": "php", "HTML": "html", "CSS": "css",
         "SCSS": "sass", "Dart": "dart", "Java": "java", "C": "c", "C++": "cpp", "C#": "cs", "R": "r",
         "Kotlin": "kotlin", "Swift": "swift", "Go": "go", "Rust": "rust", "Ruby": "ruby", "Lua": "lua",
         "Shell": "bash", "PowerShell": "powershell", "Dockerfile": "docker", "Vue": "vue", "Svelte": "svelte",
         "Jupyter Notebook": "py", "Astro": "astro", "Solidity": "solidity", "Scala": "scala", "Elixir": "elixir"}


def request(url, data=None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": f"{USER}-readme-updater"}
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp), resp.headers.get("Link", "")


def paginate(url):
    items = []
    while url:
        page, link = request(url)
        items.extend(page)
        nxt = re.search(r'<([^>]+)>;\s*rel="next"', link or "")
        url = nxt.group(1) if nxt else None
    return items


def get_repos():
    if PAT:
        repos = paginate(f"{API}/user/repos?affiliation=owner&visibility=all&per_page=100")
    else:
        repos = paginate(f"{API}/users/{USER}/repos?type=owner&per_page=100")
    profile_repo = f"{USER}/{USER}".lower()
    return [r for r in repos if not r["fork"] and not r.get("archived") and r["full_name"].lower() != profile_repo]


def language_totals(repos):
    totals = {}
    for r in repos:
        try:
            langs, _ = request(f"{API}/repos/{r['full_name']}/languages")
        except urllib.error.HTTPError:
            continue
        for name, size in langs.items():
            if name in IGNORED_LANGUAGES:
                continue
            totals[name] = totals.get(name, 0) + size
    return totals


def contributions():
    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          totalCommitContributions
          totalPullRequestContributions
          totalIssueContributions
          restrictedContributionsCount
          contributionCalendar {
            totalContributions
            weeks { contributionDays { date contributionCount } }
          }
        }
      }
    }"""
    data, _ = request(f"{API}/graphql", {"query": query, "variables": {"login": USER}})
    if "errors" in data:
        raise RuntimeError(data["errors"])
    return data["data"]["user"]["contributionsCollection"]


def streaks(days):
    """days: list of (date, count) sorted ascending. Returns (current, longest)."""
    longest = run = 0
    for _, count in days:
        run = run + 1 if count > 0 else 0
        longest = max(longest, run)
    current = 0
    items = list(days)
    if items and items[-1][1] == 0:   # today without activity yet does not break the streak
        items = items[:-1]
    for _, count in reversed(items):
        if count == 0:
            break
        current += 1
    return current, longest


def fmt_int(n):
    return f"{n:,}".replace(",", ".")


def section_activity(cc, repos):
    days = [(d["date"], d["contributionCount"]) for w in cc["contributionCalendar"]["weeks"] for d in w["contributionDays"]]
    current, longest = streaks(days)
    last30 = sum(c for _, c in days[-30:])
    active_days = sum(1 for _, c in days if c > 0)
    public = [r for r in repos if not r["private"]]
    stars = sum(r["stargazers_count"] for r in public)
    rows = [
        ("Contributions (last 12 months)", fmt_int(cc["contributionCalendar"]["totalContributions"])),
        ("Commits (last 12 months)", fmt_int(cc["totalCommitContributions"])),
        ("Pull requests (last 12 months)", fmt_int(cc["totalPullRequestContributions"])),
        ("Contributions (last 30 days)", fmt_int(last30)),
        ("Active days (last 12 months)", fmt_int(active_days)),
        ("Current streak", f"{current} day{'s' if current != 1 else ''}"),
        ("Longest streak", f"{longest} day{'s' if longest != 1 else ''}"),
        ("Public repositories", fmt_int(len(public))),
        ("Stars received", fmt_int(stars)),
    ]
    out = ["| Metric | Value |", "| --- | ---: |"]
    out += [f"| {k} | **{v}** |" for k, v in rows]
    if cc.get("restrictedContributionsCount"):
        out.append("")
        out.append(f"<sub>Includes {fmt_int(cc['restrictedContributionsCount'])} contributions to private repositories.</sub>")
    return "\n".join(out)


def section_languages(totals):
    if not totals:
        return "_No language data yet._"
    total = sum(totals.values())
    top = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:TOP_LANGUAGES]
    width = max(len(name) for name, _ in top)
    icons = []
    for name, _ in top:
        icon = ICONS.get(name)
        if icon and icon not in icons:
            icons.append(icon)
    lines = []
    if icons:
        lines.append(f'<p align="center"><img src="https://skillicons.dev/icons?i={",".join(icons)}&perline=8" /></p>')
        lines.append("")
    lines.append("```text")
    for name, size in top:
        pct = size / total * 100
        filled = max(1, round(pct / 100 * BAR_WIDTH)) if pct >= 0.5 else 0
        bar = "█" * filled + "░" * (BAR_WIDTH - filled)
        lines.append(f"{name.ljust(width)}  {bar}  {pct:5.1f} %")
    lines.append("```")
    note = "public and private repositories" if PAT else "public repositories"
    lines.append(f"<sub>Share of code by bytes across my own {note} (forks excluded).</sub>")
    return "\n".join(lines)


def section_repos(repos):
    public = sorted((r for r in repos if not r["private"]), key=lambda r: r["pushed_at"], reverse=True)[:RECENT_REPOS]
    if not public:
        return "_No public repositories yet._"
    out = ["| Repository | Description | Language | Last push |", "| --- | --- | --- | --- |"]
    for r in public:
        desc = (r.get("description") or "").replace("|", "\\|").strip() or "—"
        lang = r.get("language") or "—"
        pushed = r["pushed_at"][:10]
        stars = f" ★ {r['stargazers_count']}" if r["stargazers_count"] else ""
        out.append(f"| [{r['name']}]({r['html_url']}){stars} | {desc} | {lang} | {pushed} |")
    return "\n".join(out)


def replace(text, tag, content):
    pattern = re.compile(rf"(<!--START:{tag}-->)(.*?)(<!--END:{tag}-->)", re.S)
    if not pattern.search(text):
        print(f"warning: markers for {tag} not found", file=sys.stderr)
        return text
    return pattern.sub(lambda m: f"{m.group(1)}\n{content}\n{m.group(3)}", text)


def main():
    with open(README, encoding="utf-8") as f:
        text = f.read()
    repos = get_repos()
    text = replace(text, "LANGUAGES", section_languages(language_totals(repos)))
    text = replace(text, "REPOS", section_repos(repos))
    try:
        text = replace(text, "ACTIVITY", section_activity(contributions(), repos))
    except Exception as exc:  # GraphQL needs a token; keep the old block if it fails
        print(f"warning: activity not updated: {exc}", file=sys.stderr)
    stamp = dt.datetime.now(BOGOTA).strftime("%Y-%m-%d %H:%M")
    text = replace(text, "UPDATED", f"<sub>Last updated: {stamp} (UTC−5)</sub>")
    with open(README, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"README updated for {USER}: {len(repos)} repositories analysed")


if __name__ == "__main__":
    main()
