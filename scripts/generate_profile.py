"""Render the GitHub profile, monthly activity and local portrait picker."""

import base64
import json
import math
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import escape
from xml.etree import ElementTree as ET

import github_data as github
import portrait
from portrait import ROOT

SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, 'Cascadia Mono', 'JetBrains Mono', Consolas, monospace"
THEMES = {
    'dark': dict(dark=True, base='#0d1117', border='#24292f', text='#e6edf3',
                 secondary='#8b949e', muted='#6e7681', blue='#58a6ff'),
    'light': dict(dark=False, base='#ffffff', border='#d0d7de', text='#1f2328',
                  secondary='#57606a', muted='#6e7781', blue='#0969da'),
}


def rule(x1, y1, x2, y2, color):
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="1"/>'


def text(x, y, value, size, color, *, sans=False, bold=False, anchor='start', limit=None):
    value = str(value)
    attrs = ' font-weight="bold"' if bold else ''
    if sans:
        attrs += f' font-family="{SANS}"'
    if limit and len(value) * size * .62 > limit:
        attrs += f' textLength="{limit}" lengthAdjust="spacingAndGlyphs"'
    return (f'<text x="{x:g}" y="{y:g}" font-size="{size}" text-anchor="{anchor}" '
            f'fill="{color}"{attrs}>{escape(value, quote=False)}</text>')


def svg(title, width, height, parts):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" font-family="{MONO}" style="white-space:pre;font-variant-ligatures:none;font-variant-numeric:tabular-nums">
<title>{escape(title)}</title>
{chr(10).join(parts)}
</svg>
'''


def frame(c, height):
    return f'<rect x=".5" y=".5" width="1023" height="{height - 1}" rx="6" fill="{c["base"]}" stroke="{c["border"]}"/>'


def portrait_art(cfg, c, image, mode):
    parts = ['<defs><clipPath id="portrait"><rect width="224" height="224" rx="4"/></clipPath></defs>',
             '<g clip-path="url(#portrait)">']
    if mode == 'monogram':
        parts += [text(112, 128, cfg['avatar']['monogram'], 104, c['text'], sans=True, bold=True, anchor='middle', limit=186),
                  text(112, 177, cfg['avatar']['code'], 19, c['secondary'], anchor='middle', limit=184)]
    else:
        uri = portrait.raster(image, mode, c)
        style = ' style="image-rendering:pixelated"' if mode == 'dither-1bit' else ''
        parts.append(f'<image width="224" height="224" href="{uri}"{style}/>')
    parts += ['</g>', f'<rect x=".5" y=".5" width="223" height="223" rx="4" stroke="{c["border"]}" fill="none"/>']
    return '\n'.join(parts)


def profile_card(cfg, theme, image, mode, stats):
    c, labels = THEMES[theme], cfg['labels']
    fg, secondary = c['text'], c['secondary']
    wide = mode == 'none'
    right = 984
    if wide:
        columns = [(40, 156, 480), (512, 606, right)]
        first, pitch = 150, 36
    else:
        columns = [(304, 434, right)]
        first, pitch = 146, 33
    left = columns[0][0]
    rows = math.ceil(len(cfg['rows']) / len(columns))
    top = first - 35.5
    divider = 140 + pitch * rows if wide else 334 + pitch * max(0, rows - 6)
    height = divider + 110
    location = f'{cfg["location"]}, UTC{cfg["utc_offset_hours"]:+d}'
    body = [frame(c, height), text(left, 58, cfg['identity'], 36, fg, sans=True, bold=True, limit=196),
            text(left + 211, 58, cfg['login'], 17, secondary, limit=220),
            text(right, 58, location, 15, secondary, anchor='end', limit=225),
            text(left, 90, cfg['bio'], 18, secondary, sans=True, limit=right - left),
            rule(left, top, right, top, c['border'])]
    if not wide:
        body.append(f'<g transform="translate(40 {height // 2 - 112})">{portrait_art(cfg, c, image, mode)}</g>')
    for i, (key, value) in enumerate(cfg['rows'].items()):
        column, row = divmod(i, rows)
        x, start, end = columns[column]
        y = first + pitch * row
        link = key == 'Links'
        body += [text(x, y, key, 16.5, secondary, sans=True, limit=start - x - 16),
                 text(start, y, value, 17 if link else 16, c['blue'] if link else fg, sans=link, limit=end - start)]
    body.append(rule(left, divider - .5, right, divider - .5, c['border']))
    for i, key in enumerate(('repos', 'stars', 'commits', 'streak')):
        x = left + i * ((right - left) // 4 if wide else 185)
        label = labels[key]
        value = f'{stats[key]:,}' if stats[key] is not None else '--'
        if key == 'streak':
            value += 'd'
        if key == 'repos' and stats['contributed'] is not None:
            count = f'{stats["contributed"]:,} {labels["contrib"]}'
            label += f' · {count}' if wide else f' ({count})'
        body += [text(x, divider + 47, value, 31, fg, sans=True, bold=True, limit=min(156, right - x)),
                 text(x, divider + 72, label, 15, secondary, sans=True, limit=min(160, right - x))]
    return svg(f'{cfg["identity"]} / {cfg["login"]}', 1024, height, body)


def chart(c, labels, days, today, height):
    values, (total, peak, best, average, active, _) = github.month(days, today)
    secondary = c['secondary']
    best_label = f'{peak} ({best})' if best else '0'
    active_label = labels['active_one'] if active == 1 else labels['active']
    summary = (f'{total:,} {labels["month"]} · {labels["peak"]} {best_label} · '
               f'{active} {active_label} · {average}/{labels["day"]}')
    parts = [text(40, 48, labels['telemetry'], 22, c['text'], sans=True, bold=True, limit=99),
             text(147, 48, f'· {today:%B %Y}', 15.5, secondary, limit=380),
             text(40, 81, summary, 14.5, secondary, limit=502)]

    left, right, top, bottom = 68, 522, 123.5, height - 66.5
    step = max(1, math.ceil(peak / 2))
    for i in range(3):
        y = bottom - (bottom - top) * i / 2
        parts += [rule(left, y, right, y, c['border']),
                  text(54, y + 4, i * step, 13.5, secondary, anchor='end', limit=36)]
    # Keep one week of context early in the month without plotting future days as zeros.
    count = max(7, today.day)
    dx = (right - left) / (count - 1)
    coords = ' '.join(f'{left + i * dx:.2f},{bottom - n * (bottom - top) / (2 * step):.2f}'
                      for i, n in enumerate(values[:today.day]))
    parts.append(f'<polyline points="{coords}" stroke="{c["blue"]}" stroke-width="1.5" fill="none" stroke-linejoin="round"/>')
    end = left + (today.day - 1) * dx
    for i in range(0, count, math.ceil(count / 8)):
        x = left + i * dx
        if abs(x - end) >= 40:
            parts.append(text(x, bottom + 33, i + 1, 13.5, secondary, anchor='middle'))
    parts.append(text(end, bottom + 33, labels['today'], 13.5, c['text'], anchor='middle', limit=54))
    return parts


def build_panel(c, cfg, builds, height):
    labels = cfg['labels']
    fg, secondary = c['text'], c['secondary']
    left, right = 608, 984
    parts = [text(left, 48, labels['builds'], 22, fg, sans=True, bold=True, limit=360)]
    totals = Counter()
    for i, repo in enumerate(builds):
        totals.update(repo['languages'])
        y = 81 + i * 59
        language = repo['language'] or cfg.get('language_fallback', {}).get(cfg['featured_repos'][i])
        detail = repo['tag'] or f'{labels["updated"]} {date.fromisoformat(repo["updated"]):%b %d, %Y}'
        unit = labels['star'] if repo['stars'] == 1 else labels['stars_unit']
        parts += [text(left, y, repo['name'], 17, fg, sans=True, bold=True, limit=180),
                  text(left, y + 22, detail, 13.5, secondary, limit=right - left),
                  text(right, y, f'{repo["stars"]:,} {unit}', 14, secondary, anchor='end', limit=80),
                  rule(left, y + 34.5, right, y + 34.5, c['border'])]
        if language:
            parts.append(text(888, y, language, 14, secondary, anchor='end', limit=92))

    total = totals.total()
    languages = [(name, size) for name, size in totals.most_common(5) if size and size / total >= .005]
    if not languages:
        return parts
    y = height - 90
    parts.append(text(left, y, labels['languages'], 21, fg, sans=True, bold=True, limit=360))
    palette = [c['blue'], secondary, c['muted'], c['border'], fg]
    visible = sum(size for _, size in languages)
    start = left
    for i, (name, size) in enumerate(languages):
        width = (right - left) * size / visible
        parts.append(f'<rect x="{start:.2f}" y="{y + 17}" width="{width:.2f}" height="4" fill="{palette[i]}"/>')
        start += width
        x = (608, 682, 754, 862, 925)[i]
        limit = (62, 60, 96, 51, 63)[i]
        parts += [text(x, y + 46, name, 13.5, fg, limit=limit),
                  text(x, y + 67, f'{size / total:.1%}', 13.5, secondary, limit=limit)]
    return parts


def telemetry_card(cfg, theme, days, today, builds):
    c, labels = THEMES[theme], cfg['labels']
    height = 360 + max(0, len(builds) - 3) * 59
    body = [frame(c, height), rule(573.5, 1, 573.5, height - 1, c['border'])]
    body.extend(chart(c, labels, days, today, height))
    body.extend(build_panel(c, cfg, builds, height))
    return svg(f'{labels["telemetry"]} · {today:%B %Y}', 1024, height, body)


def validate(content):
    if len(content.encode()) > 100_000 or '<!' in content or '<?' in content:
        raise ValueError('Unexpected SVG size or declaration')
    root = ET.fromstring(content)
    allowed = {'svg', 'title', 'defs', 'g', 'rect', 'line', 'polyline', 'text', 'clipPath', 'image'}
    for node in root.iter():
        tag = node.tag.removeprefix('{http://www.w3.org/2000/svg}')
        if tag not in allowed:
            raise ValueError(f'Unexpected element: {tag}')
        for attr, value in node.attrib.items():
            name = attr.split('}')[-1].lower()
            if name == 'href':
                if tag != 'image' or not re.fullmatch(r'data:image/(jpeg|png);base64,[A-Za-z0-9+/]+=*', value):
                    raise ValueError('Only embedded JPEG/PNG images are allowed')
                base64.b64decode(value.split(',', 1)[1], validate=True)
            elif name.startswith('on') or '@import' in value.lower() or (
                    'url(' in value.lower() and value != 'url(#portrait)'):
                raise ValueError(f'Unsafe SVG attribute: {attr}')
    return root


def links(cfg):
    if any(not url.startswith('https://') for url in cfg['links'].values()):
        raise ValueError('Contact links must use HTTPS')
    return ' · '.join(f'<a href="{escape(url)}">{escape(label)}</a>' for label, url in cfg['links'].items())


def readme(cfg):
    return f'''<a href="{escape(next(iter(cfg['links'].values())))}">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/profile-dark.svg">
    <img width="100%" src="assets/profile-light.svg" alt="{escape(cfg['identity'])} / {escape(cfg['login'])}">
  </picture>
</a>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/telemetry-dark.svg">
  <img width="100%" src="assets/telemetry-light.svg" alt="{escape(cfg['labels']['telemetry'])} / {escape(cfg['labels']['builds'])}">
</picture>

<p align="center">{links(cfg)}</p>
'''


def preview(cfg, image, stats):
    def embedded(content):
        return 'data:image/svg+xml;base64,' + base64.b64encode(content.encode()).decode('ascii')

    active = cfg['avatar']['mode']
    choices, cards, rules = [], [], []
    for mode in portrait.MODES:
        if image is None and mode in ('framed-avatar', 'dither-1bit'):
            continue
        checked = ' checked' if mode == active else ''
        choices.append(f'<label><input type="radio" name="portrait" id="{mode}"{checked}>{mode}</label>')
        rules.append(f'body:has(#{mode}:checked) .{mode} {{display:block}}')
        cards.append(f'<div class="card {mode}">')
        for theme in THEMES:
            path = f'assets/profile-{theme}.svg' if checked else embedded(profile_card(cfg, theme, image, mode, stats))
            cards.append(f'<img class="{theme}" src="{path}" alt="{escape(cfg["identity"])} / {mode}">')
        cards.append('</div>')
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(cfg['identity'])} / README.md</title>
<style>
* {{box-sizing:border-box}}
body {{--base:#0d1117;--text:#e6edf3;--secondary:#8b949e;--line:#24292f;--blue:#58a6ff;
 margin:0 auto;padding:0 20px 36px;max-width:1064px;background:var(--base);color:var(--text);font:15px/1.5 {SANS};color-scheme:dark}}
body:has(#light:checked) {{--base:#ffffff;--text:#1f2328;--secondary:#57606a;--line:#d0d7de;--blue:#0969da;color-scheme:light}}
header,nav,h2 {{display:flex;align-items:baseline;gap:20px}}
header,h2 {{justify-content:space-between;margin:24px 0 20px;flex-wrap:wrap}}
header div,.modes,code {{font:14px/1.5 {MONO}}} header span,small,label {{color:var(--secondary)}}
label {{cursor:pointer}} nav label {{padding:4px 0}} input {{position:absolute;opacity:0;width:1px;margin:0}}
label:has(:checked) {{color:var(--text);text-decoration:underline;text-underline-offset:5px}}
label:hover {{color:var(--blue)}} label:has(:focus-visible) {{outline:2px solid var(--blue);outline-offset:4px}}
img,main a {{display:block;width:100%}} main a {{margin-bottom:14px}}
body:has(#zoom:checked) main {{overflow-x:auto}} body:has(#zoom:checked) main>* {{min-width:1024px}}
body:has(#dark:checked) .light,body:has(#light:checked) .dark,.card {{display:none}}
{chr(10).join(rules)}
p {{text-align:center;line-height:2;color:var(--secondary)}} a {{color:var(--blue);text-decoration:none}} a:hover {{text-decoration:underline}}
section {{border-top:1px solid var(--line);margin-top:36px}} h2 {{font-size:20px}} small {{font-weight:400;font-size:14px}}
.modes {{display:flex;flex-wrap:wrap;gap:16px 30px}}
@media(min-width:1064px) {{.zoom {{display:none}}}}
@media(max-width:650px) {{body {{padding:0 12px 24px;font-size:14px}} header,nav,h2 {{gap:12px}}}}
@media(max-width:370px) {{header span {{display:none}}}}
</style></head>
<body id="top">
<header><div><b>{escape(cfg['login'])}</b><span> / README.md</span></div><nav aria-label="Preview">
<label><input id="dark" type="radio" name="theme" checked>Dark</label><label><input id="light" type="radio" name="theme">Light</label>
<label class="zoom" title="View at original size"><input id="zoom" type="checkbox">1:1</label></nav></header>
<main><a href="{escape(next(iter(cfg['links'].values())))}">{''.join(cards)}</a>
<img class="dark" src="assets/telemetry-dark.svg" alt="{escape(cfg['labels']['telemetry'])}">
<img class="light" src="assets/telemetry-light.svg" alt="{escape(cfg['labels']['telemetry'])}"></main>
<p>{links(cfg)}</p>
<section><h2>Portrait <small>To save your choice, set <code>avatar.mode</code> in <code>profile.config.json</code>.</small></h2>
<div class="modes">{''.join(choices)}</div></section>
</body></html>
'''


def main():
    cfg = json.loads((ROOT / 'profile.config.json').read_text(encoding='utf-8'))
    mode = cfg['avatar']['mode']
    if mode not in portrait.MODES:
        raise ValueError(f'Choose avatar.mode from {portrait.MODES}')
    today = datetime.now(timezone(timedelta(hours=cfg['utc_offset_hours']))).date()
    token = github.github_token()
    stats, days, commits = github.fetch(cfg['login'], today, token)
    builds = github.fetch_builds(cfg['featured_repos'], token)
    stats['streak'] = github.month(days, today)[1][-1]
    if commits is None:
        cfg['labels']['telemetry'] = cfg['labels']['fallback']
        commits = days
    local = not os.getenv('GITHUB_ACTIONS')
    image = None
    if local or mode in ('framed-avatar', 'dither-1bit'):
        image = portrait.load(cfg['avatar'], cache_only=mode == 'none')
    files = {'README.md': readme(cfg)}
    if local:
        files['preview.html'] = preview(cfg, image, stats)
    for theme in THEMES:
        files[f'assets/profile-{theme}.svg'] = profile_card(cfg, theme, image, mode, stats)
        files[f'assets/telemetry-{theme}.svg'] = telemetry_card(cfg, theme, commits, today, builds)
    for path, content in files.items():
        if path.endswith('.svg'):
            validate(content)
    (ROOT / 'assets').mkdir(exist_ok=True)
    for path, content in files.items():
        (ROOT / path).write_text(content, encoding='utf-8', newline='\n')
    print(today, stats, cfg['labels']['telemetry'], github.month(commits, today)[1][:-1])
    for repo in builds:
        print(repo['name'], repo['language'], repo['tag'] or repo['updated'], repo['stars'], repo['languages'])
    if local:
        print('Avatar:', cfg['avatar']['source'], mode, '| Preview:', ROOT / 'preview.html')


if __name__ == '__main__':
    main()
