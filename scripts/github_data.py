"""Read-only GitHub profile, contribution calendar and public build metadata."""

import calendar
import json
import math
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def github_token():
    if os.getenv('GITHUB_TOKEN'):
        return os.environ['GITHUB_TOKEN']
    try:
        return subprocess.check_output(['gh', 'auth', 'token', '--hostname', 'github.com'],
                                       text=True, stderr=subprocess.DEVNULL, timeout=10).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def api(path, token=None, body=None):
    req = Request('https://api.github.com/' + path, headers={'User-Agent': 'profile-readme'})
    if token:
        req.add_unredirected_header('Authorization', 'Bearer ' + token)
    if body:
        req.add_header('Content-Type', 'application/json')
        req.data = json.dumps(body).encode()
    with urlopen(req, timeout=25) as response:
        return json.load(response)


def query(token, document, **variables):
    result = api('graphql', token, {'query': document, 'variables': variables})
    if result.get('errors') or not (result.get('data') or {}).get('user'):
        raise ValueError('GitHub rejected the profile query')
    return result['data']['user']


def graphql(login, token, today):
    document = '''query($login:String!, $after:String) {
      user(login:$login) {
        repositoriesContributedTo(first:1, privacy:PUBLIC, includeUserRepositories:false) { totalCount }
        repositories(first:100, after:$after, privacy:PUBLIC, ownerAffiliations:OWNER) {
          totalCount nodes { stargazerCount } pageInfo { hasNextPage endCursor }
        }
        contributionsCollection { contributionYears }
      }
    }'''
    user = query(token, document, login=login)
    repos = user['repositories']
    stars = 0
    while True:
        stars += sum(repo['stargazerCount'] for repo in repos['nodes'])
        page = repos['pageInfo']
        if not page['hasNextPage']:
            break
        repos = query(token, document, login=login, after=page['endCursor'])['repositories']

    # GitHub limits contributionsCollection to one year per field.
    years = set(user['contributionsCollection']['contributionYears']) | {today.year}
    fields = ''.join(f'''
      y{y}: contributionsCollection(from:"{y}-01-01T00:00:00Z", to:"{y}-12-31T23:59:59Z") {{
        totalCommitContributions
        contributionCalendar {{ weeks {{ contributionDays {{ date contributionCount }} }} }}
      }}''' for y in sorted(years))
    fields += f'''
      monthly: contributionsCollection(from:"{today:%Y-%m}-01T00:00:00Z", to:"{today}T23:59:59Z") {{
        totalCommitContributions
        commitContributionsByRepository(maxRepositories:100) {{
          contributions(first:31) {{ nodes {{ occurredAt commitCount }} }}
        }}
      }}'''
    history = query(token, 'query($login:String!){user(login:$login){' + fields + '}}', login=login)
    monthly = history.pop('monthly')
    commits = Counter()
    for repo in monthly['commitContributionsByRepository']:
        for node in repo['contributions']['nodes']:
            commits[date.fromisoformat(node['occurredAt'][:10])] += node['commitCount']
    if commits.total() != monthly['totalCommitContributions']:
        raise ValueError('Incomplete monthly commit totals')
    days = {date.fromisoformat(d['date']): d['contributionCount'] for year in history.values()
            for week in year['contributionCalendar']['weeks'] for d in week['contributionDays']}
    stats = dict(repos=repos['totalCount'], contributed=user['repositoriesContributedTo']['totalCount'],
                 stars=stars, commits=sum(y['totalCommitContributions'] for y in history.values()))
    return stats, days, commits


def public_days(html):
    # GitHub's public calendar joins each cell to its count via the tooltip's `for`.
    cells = dict(re.findall(r'<td\b[^>]*data-date="([\d-]+)"[^>]* id="([^"]+)"', html))
    counts = dict(re.findall(r'<tool-tip\b[^>]* for="([^"]+)"[^>]*>\s*(No|[\d,]+) contributions?\b', html))
    if not cells or not counts.keys() >= set(cells.values()):
        raise ValueError('Incomplete public GitHub calendar')
    return {date.fromisoformat(day): 0 if counts[key] == 'No' else int(counts[key].replace(',', ''))
            for day, key in cells.items()}


def rest(login, today, token):
    user = api(f'users/{login}', token)
    stars = sum(r['stargazers_count'] for page in range(1, math.ceil(user['public_repos'] / 100) + 1)
                for r in api(f'users/{login}/repos?type=owner&per_page=100&page={page}', token) if not r['private'])
    commits = api(f'search/commits?q=author:{login}+is:public&per_page=1', token)
    stats = dict(repos=user['public_repos'], contributed=None, stars=stars,
                 commits=None if commits['incomplete_results'] else commits['total_count'])
    url = f'https://github.com/users/{login}/contributions?from={today.year}-01-01&to={today}'
    with urlopen(Request(url, headers={'Accept-Language': 'en'}), timeout=20) as response:
        days = public_days(response.read().decode())
    if today not in days:
        raise ValueError('Public calendar missing current day')
    return stats, days, None


def fetch(login, today, token):
    if not re.fullmatch(r'[A-Za-z0-9-]{1,39}', login):
        raise ValueError('Invalid GitHub login')
    cache = ROOT / '.cache' / f'{login}.json'
    ci = os.getenv('GITHUB_ACTIONS')
    if token:
        try:
            stats, days, commits = graphql(login, token, today)
            if today not in days:
                raise ValueError('Incomplete GraphQL calendar')
        except (OSError, ValueError, KeyError) as error:
            print(f'GraphQL failed: {error}', file=sys.stderr)
            if getattr(error, 'code', None) == 401:
                token = None
        else:
            if not ci:
                cache.parent.mkdir(exist_ok=True)
                snapshots = [{str(d): n for d, n in series.items() if d <= today and n} for series in (days, commits)]
                cache.write_text(json.dumps([str(today), stats, *snapshots]), encoding='utf-8')
            print('Source: GitHub GraphQL')
            return stats, days, commits
    if ci:
        raise SystemExit('No complete GraphQL data; keeping the last published cards.')
    try:
        result = rest(login, today, token)
        print('Public REST fallback: commit search, no contributed-repo count.', file=sys.stderr)
        return result
    except (OSError, ValueError, KeyError) as error:
        if cache.is_file():
            day, stats, *snapshots = json.loads(cache.read_text(encoding='utf-8'))
            if day == str(today) and len(snapshots) == 2:
                print(f'GitHub unavailable ({error}); using today\'s cached counts.', file=sys.stderr)
                days, commits = [{date.fromisoformat(d): n for d, n in s.items()} for s in snapshots]
                return stats, days, commits
        raise SystemExit(f'GitHub unavailable ({error}). Set GITHUB_TOKEN or run gh auth login.') from None


def fetch_builds(repos, token):
    builds = []
    for slug in repos:
        if not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*', slug):
            raise ValueError('Expected owner/repo for each featured repository')
        cache = ROOT / '.cache' / 'builds' / (slug.lower().replace('/', '@') + '.json')
        path = 'repos/' + slug
        try:
            repo = api(path, token)
            if repo['private']:
                raise ValueError(f'Cannot feature private repository: {slug}')
            languages = api(path + '/languages', token)
            try:
                tag = api(path + '/releases/latest', token)['tag_name']
            except HTTPError as error:
                if error.code != 404:
                    raise
                tag = None
            build = dict(name=repo['name'], language=repo['language'], tag=tag, updated=repo['updated_at'][:10],
                         stars=repo['stargazers_count'], languages=languages)
        except (OSError, KeyError, json.JSONDecodeError) as error:
            if not cache.is_file() or getattr(error, 'code', None) == 404:
                raise SystemExit(f'{slug} unavailable; keeping existing cards: {error}') from None
            print(f'{slug}: using cached public build data ({error})', file=sys.stderr)
            build = json.loads(cache.read_text(encoding='utf-8'))
        else:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(build), encoding='utf-8')
        builds.append(build)
    return builds


def month(days, today):
    length = calendar.monthrange(today.year, today.month)[1]
    elapsed = [days.get(today.replace(day=d), 0) for d in range(1, today.day + 1)]
    total, peak = sum(elapsed), max(elapsed)
    best = today.replace(day=elapsed.index(peak) + 1).strftime('%b %d') if peak else None
    # An unfinished day doesn't break yesterday's streak.
    cursor = today if elapsed[-1] else today - timedelta(days=1)
    streak = 0
    while days.get(cursor, 0):
        streak += 1
        cursor -= timedelta(days=1)
    metrics = total, peak, best, f'{total / today.day:.1f}', sum(v > 0 for v in elapsed), streak
    return elapsed + [None] * (length - today.day), metrics
