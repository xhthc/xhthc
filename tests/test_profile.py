import base64
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import github_data as github
import portrait
import generate_profile as profile

CONFIG = json.loads((ROOT / 'profile.config.json').read_text(encoding='utf-8'))
IMAGE = Image.linear_gradient('L').convert('RGB')
STATS = dict(repos=10, contributed=7, stars=4, commits=1234, streak=8)
BUILDS = [dict(name='Demo', language='Java', tag='v1.2.3', updated='2026-03-01', stars=3,
               languages={'Java': 300, 'Lua': 10}),
          dict(name='Tool', language='Rust', tag=None, updated='2026-03-02', stars=1,
               languages={'Rust': 90, 'Java': 10})]


class ProfileTests(unittest.TestCase):
    def test_atkinson_diffuses_one_eighth_to_six_neighbors(self):
        # Isolate each neighbor so earlier threshold crossings cannot affect later ones.
        for pixel in ((2, 0), (3, 0), (0, 1), (1, 1), (2, 1), (1, 2)):
            im = Image.new('L', (5, 4), 0)
            im.putpixel((1, 0), 120)
            im.putpixel(pixel, 114)
            self.assertEqual(portrait.atkinson(im).getpixel(pixel), 1)
        im = Image.new('L', (5, 1), 0)
        im.putpixel((0, 0), 120)
        im.putpixel((1, 0), 112)
        self.assertEqual(portrait.atkinson(im).getpixel((1, 0)), 0)

    def test_each_portrait_is_self_contained_in_both_themes(self):
        for theme in profile.THEMES:
            for mode in ('framed-avatar', 'dither-1bit', 'monogram'):
                svg = profile.profile_card(CONFIG, theme, IMAGE, mode, STATS)
                root = profile.validate(svg)
                self.assertIsNotNone(root.find('.//{*}clipPath'))
                lines = {node.text: float(node.get('y')) for node in root.findall('.//{*}text')}
                self.assertEqual(lines[CONFIG['identity']], lines[CONFIG['login']])
                self.assertLess(lines['10'], lines[f'{CONFIG["labels"]["repos"]} (7 {CONFIG["labels"]["contrib"]})'])
                self.assertEqual(sum(CONFIG['location'] in line for line in lines), 1)
                self.assertFalse(any('ONLINE' in line or '[WIN11]' in line or line.startswith('0x0') for line in lines))
                self.assertEqual(len(root.findall('.//{*}rect')), 3)  # canvas, clip and portrait border
                clip = root.find('.//{*}clipPath/{*}rect')
                self.assertEqual((clip.get('width'), clip.get('height'), clip.get('rx')), ('224', '224', '4'))
                top, bottom = root.findall('./{*}line')
                self.assertAlmostEqual(float(bottom.get('y1')) - float(top.get('y1')), 224, delta=1)
                image = root.find('.//{*}image')
                if mode == 'monogram':
                    self.assertIsNone(image)
                    self.assertIn(CONFIG['avatar']['monogram'], lines)
                    self.assertIn(CONFIG['avatar']['code'], lines)
                    continue
                prefix, data = image.get('href').split(',')
                payload = base64.b64decode(data, validate=True)
                with Image.open(BytesIO(payload)) as im:
                    if mode == 'framed-avatar':
                        self.assertEqual((prefix, im.size), ('data:image/jpeg;base64', (320, 320)))
                        self.assertLessEqual(len(payload), 45000)
                    else:
                        self.assertEqual((prefix, im.size), ('data:image/png;base64', (128, 128)))
                        self.assertEqual(payload[24], 1)  # PNG IHDR bit depth
                        self.assertEqual(len(im.getcolors()), 2)
                        expected = '0d1117e6edf3' if theme == 'dark' else '1f2328ffffff'
                        self.assertEqual(bytes(im.getpalette()[:6]).hex(), expected)
                        self.assertIn('pixelated', svg)

    def test_none_uses_full_width_without_image_or_placeholder(self):
        for theme in profile.THEMES:
            svg = profile.profile_card(CONFIG, theme, None, 'none', STATS)
            root = profile.validate(svg)
            self.assertNotIn('data:image', svg)
            self.assertEqual({e.tag.split('}')[-1] for e in root.iter()}, {'svg', 'title', 'rect', 'text', 'line'})
            self.assertEqual(len(root.findall('./{*}rect')), 1)
            lines = root.findall('./{*}line')
            self.assertEqual([(e.get('x1'), e.get('x2')) for e in lines], [('40', '984')] * 2)
            positions = {e.text: (float(e.get('x')), float(e.get('y'))) for e in root.findall('./{*}text')}
            self.assertEqual(positions[CONFIG['identity']][0], 40)
            self.assertEqual(positions[CONFIG['identity']][1], positions[CONFIG['login']][1])
            self.assertIn(CONFIG['bio'], positions)
            self.assertIn(f'{CONFIG["location"]}, UTC{CONFIG["utc_offset_hours"]:+d}', positions)
            for left, right in [('System', 'Models'), ('Languages', 'Spoken'), ('Tools', 'Links')]:
                self.assertEqual(positions[left][1], positions[right][1])
                self.assertLess(positions[left][0], positions[right][0])
                for key in (left, right):
                    self.assertEqual(positions[key][1], positions[CONFIG['rows'][key]][1])
            for i, (value, label) in enumerate(zip(('10', '4', '1,234', '8d'),
                                                  ('Repos · 7 contrib', 'Stars', 'Commits', 'Streak'))):
                self.assertEqual(positions[value][0], 40 + i * 236)
                self.assertEqual(positions[value][0], positions[label][0])
                self.assertLess(positions[value][1], positions[label][1])

    def test_action_can_render_vector_only_without_the_portrait_server(self):
        with (TemporaryDirectory(dir=ROOT) as folder, patch.object(profile, 'ROOT', Path(folder)),
              patch.dict(os.environ, GITHUB_ACTIONS='true', GITHUB_TOKEN='test'),
              patch.object(portrait, 'load', side_effect=OSError('offline')),
              patch.object(github, 'fetch', return_value=(STATS.copy(), {}, {})),
              patch.object(github, 'fetch_builds', return_value=BUILDS), redirect_stdout(StringIO())):
            for mode in ('none', 'monogram'):
                cfg = dict(CONFIG, avatar=dict(CONFIG['avatar'], mode=mode))
                (Path(folder) / 'profile.config.json').write_text(json.dumps(cfg), encoding='utf-8')
                profile.main()
                for theme in profile.THEMES:
                    top = Path(folder) / 'assets' / f'profile-{theme}.svg'
                    self.assertNotIn('<image', top.read_text(encoding='utf-8'))
            self.assertFalse((Path(folder) / 'preview.html').exists())

    def test_none_preview_works_without_a_cached_portrait_or_network(self):
        cfg = dict(CONFIG, avatar=dict(CONFIG['avatar'], mode='none', source='github'))
        with (TemporaryDirectory(dir=ROOT) as folder, patch.object(profile, 'ROOT', Path(folder)),
              patch.object(portrait, 'ROOT', Path(folder)), patch.dict(os.environ, GITHUB_ACTIONS='', GITHUB_TOKEN='test'),
              patch.object(portrait, 'urlopen', side_effect=AssertionError('unexpected avatar request')),
              patch.object(github, 'fetch', return_value=(STATS.copy(), {}, {})),
              patch.object(github, 'fetch_builds', return_value=BUILDS), redirect_stdout(StringIO())):
            (Path(folder) / 'profile.config.json').write_text(json.dumps(cfg), encoding='utf-8')
            profile.main()
            html = (Path(folder) / 'preview.html').read_text(encoding='utf-8')
            self.assertIn('id="none" checked', html)
            self.assertNotIn('id="framed-avatar"', html)

    def test_leap_month_uses_elapsed_days_and_streak_crosses_boundary(self):
        days = {date(2024, 1, 31): 9, date(2024, 2, 1): 2, date(2024, 2, 2): 5,
                date(2024, 2, 3): 0, date(2024, 2, 4): 300}
        values, stats = github.month(days, date(2024, 2, 3))
        self.assertEqual(len(values), 29)
        self.assertEqual(values[:4], [2, 5, 0, None])
        self.assertEqual(stats, (7, 5, 'Feb 02', '2.3', 2, 3))

    def test_no_activity_has_no_fake_peak(self):
        values, stats = github.month({}, date(2026, 4, 30))
        self.assertEqual(values, [0] * 30)
        self.assertEqual(stats, (0, 0, None, '0.0', 0, 0))

    def test_public_calendar_joins_tooltips_by_id(self):
        html = '''<td data-date="2026-02-01" id="d1"></td><td data-date="2026-02-02" id="d2"></td>
                  <tool-tip for="d2">No contributions on February 2nd.</tool-tip>
                  <tool-tip for="d1">1,250 contributions on February 1st.</tool-tip>'''
        self.assertEqual(github.public_days(html), {date(2026, 2, 1): 1250, date(2026, 2, 2): 0})
        with self.assertRaises(ValueError):
            github.public_days('<html>Rate limited</html>')

    def test_graphql_paginates_stars_and_sums_distinct_years(self):
        def repos(stars, more):
            return dict(totalCount=2, nodes=[dict(stargazerCount=stars)],
                        pageInfo=dict(hasNextPage=more, endCursor='next'))

        user = dict(repositoriesContributedTo=dict(totalCount=3),
                    contributionsCollection=dict(contributionYears=[2026, 2025]), repositories=repos(4, True))
        years = {f'y{year}': dict(totalCommitContributions=year - 2000, contributionCalendar=dict(
            weeks=[dict(contributionDays=[dict(date=f'{year}-01-01', contributionCount=3)])]))
                 for year in (2025, 2026)}
        years['monthly'] = dict(totalCommitContributions=2, commitContributionsByRepository=[
            dict(contributions=dict(nodes=[dict(occurredAt='2026-01-01T08:00:00Z', commitCount=1)])),
            dict(contributions=dict(nodes=[dict(occurredAt='2026-01-01T08:00:00Z', commitCount=1)]))])
        with patch.object(github, 'query', side_effect=[user, dict(repositories=repos(2, False)), years]):
            stats, days, commits = github.graphql('xhthc', 'token', date(2026, 1, 1))
        self.assertEqual(stats, dict(repos=2, contributed=3, stars=6, commits=51))
        self.assertEqual(days[date(2026, 1, 1)], 3)
        self.assertEqual(commits, {date(2026, 1, 1): 2})

    def test_api_outage_reuses_only_todays_local_snapshot_and_stops_in_ci(self):
        today = date(2026, 12, 20)
        data = ({'repos': 10}, {today: 2}, {today: 1})
        with (TemporaryDirectory(dir=ROOT) as folder, patch.object(github, 'ROOT', Path(folder)),
              patch.dict(os.environ, GITHUB_ACTIONS='', GITHUB_TOKEN='test'),
              patch.object(github, 'graphql', side_effect=[data, OSError(), OSError(), OSError()]),
              patch.object(github, 'rest', side_effect=OSError()), redirect_stderr(StringIO()),
              redirect_stdout(StringIO())):
            self.assertEqual(github.fetch('xhthc', today, 'test'), data)
            self.assertEqual(github.fetch('xhthc', today, 'test'), data)
            with self.assertRaises(SystemExit):
                github.fetch('xhthc', date(2026, 12, 21), 'test')
            os.environ['GITHUB_ACTIONS'] = 'true'
            with self.assertRaises(SystemExit):
                github.fetch('xhthc', today, 'test')

    def test_build_cache_is_per_repo_and_handles_missing_release(self):
        repo = dict(name='Demo', private=False, language='Java', updated_at='2026-03-01T10:00:00Z', stargazers_count=3)
        with (TemporaryDirectory(dir=ROOT) as folder, patch.object(github, 'ROOT', Path(folder)),
              patch.object(github, 'api', side_effect=[repo, {'Java': 300}, HTTPError('', 404, '', {}, None),
                                                      OSError(), OSError()]), redirect_stderr(StringIO())):
            live = github.fetch_builds(['u/Demo'], 'token')
            self.assertEqual(live[0]['updated'], '2026-03-01')
            self.assertIsNone(live[0]['tag'])
            self.assertEqual(github.fetch_builds(['u/Demo'], 'token'), live)
            with self.assertRaises(SystemExit):
                github.fetch_builds(['u/Other'], 'token')

    def test_builds_reject_private_and_invalid_sources(self):
        with patch.object(github, 'api', return_value={'private': True}):
            for repo in ('u/private', '../foo?token', 'https://other.invalid/repo'):
                with self.assertRaises(ValueError):
                    github.fetch_builds([repo], 'token')

    def test_telemetry_renders_builds_bytes_and_only_elapsed_days(self):
        for theme in profile.THEMES:
            for day in (1, 20, 31):
                today = date(2026, 12, day)
                svg = profile.telemetry_card(CONFIG, theme, {today: 17}, today, BUILDS)
                root = profile.validate(svg)
                self.assertIsNone(root.find('.//{*}linearGradient'))
                line = root.find('.//{*}polyline')
                self.assertEqual((line.get('stroke-width'), line.get('fill')), ('1.5', 'none'))
                self.assertEqual(len(line.get('points').split()), day)
                self.assertIn('v1.2.3', svg)
                self.assertIn('Mar 02, 2026', svg)
                self.assertIn('75.6%', svg)
                self.assertIn('22.0%', svg)
                self.assertIn('2.4%', svg)

    def test_project_fallback_is_optional_and_never_overrides_github(self):
        slug = 'NoizWorks/MediaLatch'
        repo = dict(BUILDS[0], name='MediaLatch', language=None, stars=1, languages={})
        for fallback, live, expected in [(None, None, None), ('C#', None, 'C#'), ('C#', 'Rust', 'Rust')]:
            cfg = dict(CONFIG, featured_repos=[slug], language_fallback={slug: fallback})
            svg = profile.telemetry_card(cfg, 'light', {}, date(2026, 12, 1), [dict(repo, language=live)])
            words = [n.text for n in profile.validate(svg).findall('.//{*}text')]
            self.assertNotIn('N/A', words)
            self.assertIn('1 star', words)
            self.assertEqual([word for word in words if word in ('C#', 'Rust')], [expected] if expected else [])

    def test_top_five_languages_filter_raw_shares_before_rounding(self):
        languages = {'Java': 6967, 'Rust': 2682, 'PowerShell': 139, 'Lua': 124, 'Python': 85, 'METAFONT': 3}
        today = date(2026, 12, 20)
        for data, hidden, share in [(languages, 'METAFONT', '69.7%'),
                                    ({'A': 9901, 'B': 50, 'Noise': 49}, 'Noise', '0.5%'),
                                    ({'A': 90, 'B': 2, 'C': 2, 'D': 2, 'E': 2, 'Sixth': 2}, 'Sixth', '90.0%')]:
            svg = profile.telemetry_card(CONFIG, 'dark', {}, today, [dict(BUILDS[0], languages=data)])
            self.assertNotIn(hidden, svg)
            self.assertIn(share, svg)
            bars = profile.validate(svg).findall('.//{*}rect[@height="4"]')
            self.assertEqual(len(bars), min(len(data) - 1, 5))
            self.assertEqual(sum(r.get('fill') == '#58a6ff' for r in bars), 1)

    def test_both_cards_have_aa_text_contrast_and_no_decorations(self):
        def luminance(color):
            channels = [v / 255 for v in bytes.fromhex(color[1:])]
            linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
            return sum(c * w for c, w in zip(linear, (.2126, .7152, .0722)))

        for theme, bg in [('dark', '#0d1117'), ('light', '#ffffff')]:
            cards = [profile.profile_card(CONFIG, theme, IMAGE, mode, STATS) for mode in portrait.MODES]
            cards.append(profile.telemetry_card(CONFIG, theme, {}, date(2026, 12, 1), BUILDS))
            for svg in cards:
                root = profile.validate(svg)
                self.assertEqual(root.find('./{*}rect').get('fill'), bg)
                tags = {node.tag.split('}')[-1] for node in root.iter()}
                self.assertFalse(tags & {'circle', 'path', 'polygon', 'linearGradient', 'filter'})
                for node in root.findall('.//{*}text'):
                    low, high = sorted([luminance(bg), luminance(node.get('fill'))])
                    self.assertGreaterEqual((high + .05) / (low + .05), 4.5, node.text)

    def test_xml_escapes_text_and_rejects_unsafe_elements(self):
        cfg = dict(CONFIG, rows={'BIO': '<script>alert("A&B")</script>'})
        svg = profile.profile_card(cfg, 'dark', IMAGE, 'framed-avatar', STATS)
        self.assertIn(cfg['rows']['BIO'], ''.join(profile.validate(svg).itertext()))
        for content in ('<script/>', '<foreignObject/>', '<image href="https://example.org/a"/>',
                        '<line onload="alert(1)"/>', '<style>@import "foo";</style>', '<linearGradient/>', '<filter/>'):
            with self.assertRaises(ValueError):
                profile.validate(svg.replace('</svg>', content + '</svg>'))

    def test_readme_links_workflow_and_preview_use_new_assets(self):
        readme = profile.readme(CONFIG)
        self.assertEqual(readme.count('<picture>'), 2)
        self.assertEqual(readme.count('href="https://noiz.bio/fs0x1337"'), 2)
        html = profile.preview(dict(CONFIG, avatar=dict(CONFIG['avatar'], mode='none')), IMAGE, STATS)
        self.assertEqual(html.count('name="portrait"'), 4)
        self.assertIn('id="none" checked', html)
        self.assertNotIn('<script', html)
        workflow = (ROOT / '.github/workflows/update-profile.yml').read_text(encoding='utf-8')
        for name in ('profile', 'telemetry'):
            self.assertIn('assets/' + name + '-{dark,light}.svg', workflow)
            for theme in profile.THEMES:
                path = f'assets/{name}-{theme}.svg'
                self.assertIn(path, readme)
                self.assertIn(path, html)


if __name__ == '__main__':
    unittest.main()
