#!/usr/bin/env python3
"""Measure mapped UI pages with external tools; preserve unavailable results explicitly."""
import argparse
import base64
from datetime import datetime, timezone
import html
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote, urlsplit, urlunsplit

DIMENSIONS = ('type', 'text', 'bg', 'border', 'radius', 'shadow', 'transition', 'icon')
WORDS = {'nodes': 'elements', 'graphics': 'SVG/canvas graphics', 'type': 'type styles',
         'text': 'text colors', 'bg': 'surface colors', 'border': 'border colors',
         'radius': 'corner radii', 'shadow': 'shadow styles', 'shadowUses': 'shadowed elements',
         'transition': 'transition styles', 'transitionUses': 'animated properties',
         'icon': 'icon shapes', 'iconUses': 'icons'}


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def run_tool(runtime, script, arguments, timeout):
    if not script:
        raise ValueError('tool path is not configured')
    script_path = Path(script).resolve()
    if not script_path.is_file():
        raise ValueError('configured tool file is missing')
    result = subprocess.run([runtime, str(script_path)] + arguments, capture_output=True,
                            text=True, timeout=timeout)
    if result.returncode:
        raise ValueError('tool exited {}: {}'.format(result.returncode, (result.stderr or result.stdout)[-600:]))
    return result.stdout


def tool_json(runtime, script, arguments, timeout):
    try:
        value = json.loads(run_tool(runtime, script, arguments, timeout))
        if not isinstance(value, dict) or 'error' in value:
            raise ValueError('tool must emit a JSON object without an error field')
        return value
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {'error': str(exc)}


def stats(document):
    if not isinstance(document, dict):
        raise ValueError('anatomy output must be a JSON object')
    counts, hist = document.get('counts'), document.get('hist')
    if not isinstance(counts, dict) or not isinstance(hist, dict):
        raise ValueError('anatomy output needs counts and hist objects')
    for name in ('nodes', 'svgs', 'canvases'):
        if not number(counts.get(name)):
            raise ValueError('anatomy count missing or invalid: ' + name)
    result = {'nodes': counts['nodes'], 'graphics': counts['svgs'] + counts['canvases']}
    for name in DIMENSIONS:
        rows = hist.get(name)
        if not isinstance(rows, list) or any(not isinstance(r, dict) or not number(r.get('n')) for r in rows):
            raise ValueError('anatomy histogram missing or invalid: ' + name)
        result[name] = len(rows)
        result[name + 'Uses'] = sum(row['n'] for row in rows)
    return result


def measure(url, prefix, width, height, args):
    output = prefix.with_suffix('.json')
    shot = prefix.with_suffix('.png')
    # Never mistake stale output from an earlier attempt for a successful measurement.
    for path in (output, shot):
        if path.exists():
            path.unlink()
    try:
        run_tool(args.anatomy_runtime, args.anatomy,
                 [url, '--root', args.root, '--width', str(width), '--height', str(height),
                  '--wait-ms', str(args.wait_ms), '--max-nodes', '3000', '--depth', '40',
                  '--shot', str(shot), '--out', str(output)], args.timeout)
        return stats(json.loads(output.read_text(encoding='utf-8'))), None
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {}, str(exc)


def cropped_pair(ref, cand, width, height):
    try:
        from PIL import Image
    except ImportError:
        return {}, 'Pillow unavailable; first-screen crops and image measurements skipped'
    images = {}
    try:
        for side, path in (('ref', ref), ('cand', cand)):
            with Image.open(path) as image:
                if image.width != width or image.height < height:
                    raise ValueError('screenshot must have viewport width and at least viewport height; use device scale 1')
                target = path.with_name(path.stem + '.top.png')
                image.convert('RGB').crop((0, 0, width, height)).save(target)
                images[side] = target.name
        return images, None
    except (OSError, ValueError) as exc:
        return {}, str(exc)


def gaps(reference, candidate):
    ranked = []
    for key, words in WORDS.items():
        r, c = reference.get(key), candidate.get(key)
        if r and c is not None and c < r * 0.8:
            ranked.append(((r - c) / r, 'candidate has {} {}, reference {}'.format(c, words, r)))
    return [sentence for _, sentence in sorted(ranked, reverse=True)]


def page_url(base, page, pattern):
    parts = urlsplit(base)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query,
                       pattern.replace('{page}', quote(page, safe=''))))


def parse_pages(value):
    result = []
    for item in value.split(','):
        pair = item.strip().split(':')
        if len(pair) == 1:
            pair *= 2
        if len(pair) != 2 or any(not re.fullmatch(r'[A-Za-z0-9_-]+', x) for x in pair):
            raise ValueError('pages must be comma-separated names or reference:candidate pairs')
        if any(pair[0] == previous[0] for previous in result):
            raise ValueError('duplicate reference page name')
        result.append(pair)
    return result


def parse_viewports(values):
    result = []
    for value in values or ['desk:1440x900', 'phone:390x844']:
        match = re.fullmatch(r'([A-Za-z0-9_-]+):([1-9][0-9]*)x([1-9][0-9]*)', value)
        if not match:
            raise ValueError('viewport must be LABEL:WIDTHxHEIGHT')
        label, width, height = match.groups()
        if any(label == row[0] for row in result):
            raise ValueError('duplicate viewport label')
        result.append((label, int(width), int(height)))
    return result


def image_data(path):
    return 'data:image/png;base64,' + base64.b64encode(path.read_bytes()).decode('ascii')


def write_reports(out, report):
    md = ['# UI gap report', '', 'Status: ' + report['status'],
          'Counts identify omissions; they do not certify appearance or behavior.', '']
    figures = []
    for key, row in report['pages'].items():
        md += ['## ' + key, '', '| Measure | Reference | Candidate |', '|---|---|---|']
        md += ['| {} | {} | {} |'.format(label, row['ref'].get(k, 'unavailable'),
                                        row['cand'].get(k, 'unavailable')) for k, label in WORDS.items()]
        difference = row['shotdiff']
        if 'ratio' in difference:
            md += ['', 'First-screen pixel difference: {:.2f}%'.format(100 * difference['ratio'])]
        md += ['', 'Count gaps: ' + ('; '.join(row['gaps']) if row['gaps'] else
                                    ('unavailable' if not row['ref'] or not row['cand'] else 'none detected')), '']
        md += ['Unavailable: ' + error for error in row['errors']]
        pair = []
        for side, label in (('ref', 'Reference'), ('cand', 'Candidate')):
            name = row['images'].get(side)
            if name:
                pair.append('<div><p>{}</p><img alt="{} {}" src="{}"></div>'.format(
                    label, html.escape(key, quote=True), label, image_data(out / name)))
        if pair:
            figures.append('<figure><figcaption>{}</figcaption><div class="pair">{}</div></figure>'.format(
                html.escape(key), ''.join(pair)))
    for warning in report['warnings']:
        md += ['', 'Warning: ' + warning]
    (out / 'gap.md').write_text('\n'.join(md) + '\n', encoding='ascii', errors='backslashreplace')
    (out / 'gap.json').write_text(json.dumps(report, indent=2, ensure_ascii=True) + '\n', encoding='ascii')
    page = '''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>UI comparison</title><style>body{font:16px/1.5 system-ui;margin:24px}figure{margin:24px 0}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}.pair img{max-width:100%%;border:1px solid #ccc}
figcaption{font-weight:bold}</style><h1>First-screen comparison</h1><p>Status: %s</p>%s</html>''' % (
        html.escape(report['status']), ''.join(figures) or '<p>No cropped screenshots available. Read gap.md for errors.</p>')
    (out / 'comparison.html').write_text(page, encoding='ascii', errors='xmlcharrefreplace')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ref', required=True, help='Reference base URL')
    parser.add_argument('--cand', required=True, help='Candidate base URL')
    parser.add_argument('--pages', required=True, help='home,out:outputs,rec:records')
    parser.add_argument('--out', required=True, type=Path, help='New or empty output directory')
    parser.add_argument('--round', type=int, help='Positive round number for report discovery')
    parser.add_argument('--viewport', action='append', help='LABEL:WIDTHxHEIGHT; repeat (default: desk and phone)')
    parser.add_argument('--fragment', default='view={page}', help='Hash route template; replaces the existing fragment')
    parser.add_argument('--root', default='body', help='DOM root selector')
    parser.add_argument('--wait-ms', type=int, default=3500)
    parser.add_argument('--timeout', type=float, default=180, help='Per-tool timeout in seconds')
    parser.add_argument('--anatomy', default=os.environ.get('UI_GAP_ANATOMY'), help='External anatomy script path')
    parser.add_argument('--diff', default=os.environ.get('UI_GAP_DIFF'), help='External pixel-diff script path')
    parser.add_argument('--harmony', default=os.environ.get('UI_GAP_HARMONY'), help='External color/layer script path')
    parser.add_argument('--anatomy-runtime', default=os.environ.get('UI_GAP_ANATOMY_RUNTIME', 'node'))
    parser.add_argument('--diff-runtime', default=os.environ.get('UI_GAP_DIFF_RUNTIME', 'node'))
    parser.add_argument('--harmony-runtime', default=os.environ.get('UI_GAP_HARMONY_RUNTIME', sys.executable))
    args = parser.parse_args(argv)
    try:
        pages = parse_pages(args.pages)
        viewports = parse_viewports(args.viewport)
        if args.timeout <= 0 or args.wait_ms < 0 or (args.round is not None and args.round < 1):
            raise ValueError('timeout and round must be positive; wait-ms must be nonnegative')
        if '{page}' not in args.fragment:
            raise ValueError('--fragment must contain {page}')
        for url in (args.ref, args.cand):
            if urlsplit(url).scheme not in ('http', 'https'):
                raise ValueError('base URLs must use http or https')
        if args.out.exists() and any(args.out.iterdir()):
            raise ValueError('output directory must be empty; use a new directory for every measurement')
        args.out.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    out = args.out.resolve()
    report = {'schema_version': 1, 'round': args.round, 'measured_at': datetime.now(timezone.utc).isoformat(),
              'ref': args.ref, 'cand': args.cand, 'status': 'complete', 'pages': {}, 'warnings': []}
    signatures = {}
    for reference_page, candidate_page in pages:
        for tag, width, height in viewports:
            key = reference_page + '-' + tag
            row = {'ref': {}, 'cand': {}, 'images': {}, 'errors': [], 'gaps': [],
                   'viewport': {'width': width, 'height': height},
                   'reference_page': reference_page, 'candidate_page': candidate_page}
            for side, base, page in (('ref', args.ref, reference_page), ('cand', args.cand, candidate_page)):
                # The final suffix is reserved for the output format.
                prefix = out / (key + '.' + side + '.measure')
                row[side], error = measure(page_url(base, page, args.fragment), prefix, width, height, args)
                if error:
                    row['errors'].append(side + ' anatomy: ' + error)
            row['images'], error = cropped_pair(out / (key + '.ref.png'), out / (key + '.cand.png'), width, height)
            if error:
                row['errors'].append(error)
                row['shotdiff'] = {'error': 'first-screen screenshots unavailable'}
                row['harmony'] = {'error': 'first-screen screenshots unavailable'}
            else:
                ref_png, cand_png = [str(out / row['images'][side]) for side in ('ref', 'cand')]
                row['shotdiff'] = tool_json(args.diff_runtime, args.diff,
                    [ref_png, cand_png, '--block', '4', '--heat', str(out / (key + '.heat.png')), '--json'], args.timeout)
                if 'error' not in row['shotdiff'] and (not number(row['shotdiff'].get('ratio')) or row['shotdiff']['ratio'] > 1):
                    row['shotdiff'] = {'error': 'pixel diff output needs a ratio between 0 and 1'}
                row['harmony'] = tool_json(args.harmony_runtime, args.harmony,
                    ['ref=' + ref_png, 'cand=' + cand_png, '--json'], args.timeout)
            for category in ('shotdiff', 'harmony'):
                if 'error' in row[category]:
                    row['errors'].append(category + ': ' + row[category]['error'])
            row['gaps'] = gaps(row['ref'], row['cand'])
            if row['errors']:
                report['status'] = 'incomplete'
            for side in ('ref', 'cand'):
                if row[side]:
                    signature = (tag, side, json.dumps(row[side], sort_keys=True))
                    if signature in signatures:
                        report['warnings'].append('{} and {} have identical {} counts; verify route and data.'.format(
                            signatures[signature], key, side))
                    signatures[signature] = key
            report['pages'][key] = row
    write_reports(out, report)
    print(str(out / 'gap.md'))
    return 0 if report['status'] == 'complete' else 1


if __name__ == '__main__':
    sys.exit(main())
