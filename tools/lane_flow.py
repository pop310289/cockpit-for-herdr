#!/usr/bin/env python3
"""Read local lane evidence and emit an array of AgentLoop props. No services."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import unicodedata


REPORT_STATUSES = {'PASS': 'pass', 'NOTES': 'pass', 'ISSUES': 'fail',
                   'FAIL': 'fail', 'BLOCKED': 'fail'}
EXCERPT_LINES = 8
EXCERPT_CHARS = 1600


def read(path):
    return path.read_text(encoding='utf-8', errors='replace') if path.is_file() else ''


def clean(text, root):
    """Keep report prose, but remove local identities, paths and control codes."""
    text = str(text).replace(str(root.resolve()) + '/', '')
    text = re.sub(r'(?:[A-Za-z]:[\\/]|(?<![\w:])/(?!/)|~/)[^\s<>`\"\)\]]+', '[local path]', text)
    # A home-directory owner may also occur outside a path in a report.
    parts = root.resolve().parts
    for parent in ('Users', 'home'):
        if parent in parts and parts.index(parent) + 1 < len(parts):
            text = re.sub(re.escape(parts[parts.index(parent) + 1]), '[local user]', text, flags=re.I)
    text = text.translate(str.maketrans({'\u2014': ' - ', '\u2013': '-', '\u2019': "'", '\u201c': '"', '\u201d': '"', '\u00d7': 'x'}))
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    return ''.join(c for c in text if c in '\n\t' or 32 <= ord(c) < 127).strip()


def report_verdict(text):
    first = text.lstrip('\ufeff').splitlines()[:1]
    match = re.match(r'\s*(PASS|NOTES|ISSUES|FAIL|BLOCKED)\b', first[0]) if first else None
    return match[1] if match else None


def excerpt(text, root):
    lines = [clean(line, root)[:300] for line in text.splitlines()[:EXCERPT_LINES]]
    return '\n'.join(lines)[:EXCERPT_CHARS].splitlines() if any(lines) else ['No readable report text.']


def report_artifact(path, text, root):
    """Pending means absent; an existing unclassified report still has content."""
    if not path.is_file():
        return {'status': 'pending', 'lines': ['Report file is not available.']}
    verdict = report_verdict(text)
    artifact = {'lines': excerpt(text, root)}
    if verdict:
        artifact['status'] = REPORT_STATUSES[verdict]
    return artifact


def key(text):
    return re.sub(r'[^a-z0-9]', '', text.lower())


def sections(text):
    matches = list(re.finditer(r'^#{2,6}\s+(.+)$', text, re.M))
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        yield match[1], text[match.end():end].strip()


def verdict_sections(text, lane, components):
    """Only a component's own heading can judge it; ignore pair-wide FAILs."""
    report_sections = list(sections(text))
    for heading, body in report_sections:
        found = re.search(r'\b(FAIL|NOTES|PASS|ISSUES|BLOCKED)\b', heading)
        if not found:
            continue
        subject = heading[:found.start()].strip(' -*:_\u2014\u2013')
        explicit = re.match(r'^(k\d+)\b', subject, re.I)
        if explicit and explicit[1].lower() != lane.lower():
            continue
        subject = re.sub(r'^' + re.escape(lane) + r'\b[\s:*\-\u2014\u2013]*', '', subject, flags=re.I)
        if key(subject) not in components:
            continue
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        prose = [line for line in lines if not line.startswith('|')]
        findings = [line for line in prose if re.match(r'\d+\.\s+\*\*', line)
                    or (line.startswith('**') and re.search(r'(?i)failure|\bFAIL\b|\b[A-Z]-(?:F|N)\d|\bN\d\b', line))]
        reason = findings[0] if findings else (prose[0] if prose else heading)
        if found[1] == 'FAIL' and not findings:
            # Some reviews put the concrete defect above the component inventory
            # and cite its finding ID in the component's own verdict paragraph.
            references = set(re.findall(r'\bN\d+\b', body[:1000]))
            for other_heading, other_body in report_sections:
                if (other_heading != heading and re.search(r'\bFAIL\b', other_heading)
                        and references.intersection(re.findall(r'\bN\d+\b', other_heading))):
                    reason = other_heading + ': ' + other_body.split('\n\n', 1)[0]
                    break
        yield subject, found[1], reason


def rounds_in(root, lane):
    pattern = re.compile(re.escape(lane) + r'(?:-(\d+))?\.out\.txt$')
    rounds = []
    for log in (root / 'logs').glob(lane + '*.out.txt'):
        match = pattern.fullmatch(log.name)
        if not match:
            continue
        stem = log.name[:-8]
        done = log.with_name(stem + '.done')
        report = root / 'reports' / (stem + '.md')
        stat = log.stat()
        start = getattr(stat, 'st_birthtime', None)
        exit_match = re.search(r'\bexit\s*=\s*(-?\d+)', read(done))
        rounds.append({'number': int(match[1] or 1), 'stem': stem, 'log': log,
                       'report': report, 'text': read(report), 'start': start,
                       'end': done.stat().st_mtime if done.is_file() else None,
                       'exit': int(exit_match[1]) if exit_match else None})
    return sorted(rounds, key=lambda row: row['number'])


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec='seconds') if value is not None else 'unknown'


def build_flow(root, lane, components=()):
    if not re.fullmatch(r'[A-Za-z0-9_]+', lane):
        raise ValueError('Lane names must contain only letters, digits and underscores')
    rounds = rounds_in(root, lane)
    if not rounds:
        raise ValueError('No lane logs found for ' + lane)
    component_keys = {key(name) for name in components}
    if not component_keys:
        component_keys = {key(h) for row in rounds for h, _ in sections(row['text'])}
    reviews = []
    for path in (root / 'reports').glob('kv*.md'):
        if not re.fullmatch(r'kv\w+(?:-\d+)?\.md', path.name):
            continue
        findings = list(verdict_sections(read(path), lane, component_keys))
        if not findings:
            continue
        at = path.stat().st_mtime
        candidates = [row for row in rounds if row['end'] is not None and row['end'] <= at]
        if not candidates:
            continue
        judged = max(candidates, key=lambda row: row['end'])
        reviews.append((at, path, judged, findings))
    reviews.sort(key=lambda row: (row[0], row[1].name))
    failures = {}
    for _, path, row, findings in reviews:
        for component, verdict, reason in findings:
            if REPORT_STATUSES[verdict] == 'fail':
                failures.setdefault(row['number'], []).append(
                    '%s: %s: %s' % (path.name, component, clean(reason, root)[:700]))
    latest = rounds[-1]
    latest_reviews = [r for r in reviews if r[2] is latest]
    latest_findings = latest_reviews[-1][3] if latest_reviews else []
    verify = 'failed' if any(REPORT_STATUSES[f[1]] == 'fail' for f in latest_findings) else ('done' if latest_findings else 'queued')
    claim = report_verdict(latest['text'])
    if latest['exit'] not in (None, 0) or REPORT_STATUSES.get(claim) == 'fail':
        rewrite = 'failed'
    elif claim:
        rewrite = 'done'
    else:
        rewrite = 'running' if latest['end'] is None else 'queued'
    steps = [
        {'id': 'read', 'label': 'Read spec card', 'status': 'queued', 'summary': 'No separate read receipt recorded.'},
        {'id': 'rewrite', 'label': 'Rewrite', 'status': rewrite,
         'agent': {'id': lane, 'name': lane, 'color': '#3974b8'},
         'summary': '%d recorded rounds; latest claim: %s.' % (len(rounds), claim or 'Not stated')},
        {'id': 'guard', 'label': 'Copy guard', 'status': 'queued', 'summary': 'No copy guard result recorded.'},
        {'id': 'verify', 'label': 'Independent verify', 'status': verify,
         'summary': '; '.join('%s: %s' % (f[0], f[1]) for f in latest_findings) or 'No review of the latest completed round.'},
        {'id': 'merge', 'label': 'Merge', 'status': 'queued', 'summary': 'No merge receipt recorded.'}]
    if re.search(r'(?i)\b(?:read|reviewed|consulted)\b[^\n]{0,100}\b(?:spec|cards?)\b', latest['text']):
        steps[0].update(status='done', summary='Reading recorded in the lane report.')
    if re.search(r'(?i)\b(?:0|zero)\s+(?:shared|copied)\s+runs\b', latest['text']):
        steps[2].update(status='done', summary='Lane report records zero shared/copied runs.')
    if re.search(r'(?im)^merged(?:\s+into\s+\S+)?\s*:\s*\S+', latest['text']):
        steps[4].update(status='done', summary='Merge receipt recorded in the lane report.')
    total_time, total_tokens, has_tokens = 0, 0, False
    all_timed = True
    for row in rounds:
        if row['start'] is None or row['end'] is None or row['end'] < row['start']:
            all_timed = False
        else:
            total_time += round((row['end'] - row['start']) * 1000)
        log = read(row['log'])
        tokens = re.findall(r'(?im)^tokens used\s*\n\s*([\d,]+)\s*$', log)
        if tokens:
            has_tokens = True
            total_tokens += int(tokens[-1].replace(',', ''))
    header = read(latest['log']).split('\nuser\n', 1)[0][:4000]
    model = re.search(r'(?im)^model:\s*(\S+)', header)
    provider = re.search(r'(?im)^provider:\s*(\S+)', header)
    if model:
        steps[1]['model'] = clean(model[1], root)
    if provider and provider[1].lower() in ('openai', 'anthropic', 'claude'):
        steps[1]['logo'] = 'claude' if provider[1].lower() == 'anthropic' else provider[1].lower()
    if all_timed:
        steps[1]['time'] = total_time
    if has_tokens:
        steps[1]['tokens'] = total_tokens
    artifacts = []
    for row in rounds:
        artifact = report_artifact(row['report'], row['text'], root)
        artifact.update({'id': row['stem'] + '-report', 'title': row['report'].name,
                         'kind': 'log', 'step': 'rewrite',
                         'meta': 'Round %d; start %s; end %s; exit %s; claim %s' % (
                             row['number'], timestamp(row['start']), timestamp(row['end']),
                             row['exit'] if row['exit'] is not None else 'unknown',
                             report_verdict(row['text']) or 'not stated')})
        artifacts.append(artifact)
    for _, path, row, findings in reviews:
        verdict = report_verdict(read(path))
        scoped_text = '\n'.join('%s: %s - %s' % f for f in findings)
        artifacts.append({'id': path.stem + '-review', 'title': path.name, 'kind': 'log', 'step': 'verify',
                          'status': 'fail' if any(REPORT_STATUSES[f[1]] == 'fail' for f in findings) else 'pass',
                          'lines': excerpt(scoped_text, root),
                          'meta': 'Judges round %d; matched by completion time; report verdict %s; status uses matching components only' % (row['number'], verdict or 'not stated')})
    for folder in sorted((root / 'reports').glob(lane + '*-shots')):
        if not re.fullmatch(re.escape(lane) + r'(?:-\d+)?-shots', folder.name):
            continue
        for path in sorted(folder.glob('*')):
            if path.suffix.lower() not in ('.png', '.jpg', '.jpeg', '.webp') or path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            round_match = re.search(r'(?:round|\br)(\d+)', path.stem, re.I) or re.search(r'-(\d+)-shots$', folder.name)
            meta = 'Round ' + round_match[1] if round_match else 'Shared lane screenshot; round not recorded'
            artifacts.append({'id': clean(relative, root), 'title': clean(path.name, root), 'kind': 'screenshot',
                              'step': 'rewrite', 'src': clean(relative, root), 'meta': meta})
    reasons = ['Round %d: %s' % (n, ' | '.join(dict.fromkeys(lines))) for n, lines in sorted(failures.items())]
    return {'title': lane + ' task flow', 'subtitle': 'Recorded lane history; claims and independent reviews kept separate',
            'iteration': len(rounds), 'steps': steps,
            'loops': [{'from': 'verify', 'to': 'rewrite', 'count': len(reasons), 'label': 'Failed rounds', 'reasons': reasons}] if reasons else [],
            'artifacts': artifacts}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='Folder containing logs/ and reports/')
    parser.add_argument('lanes', nargs='+', help='Lane families to include')
    parser.add_argument('--component', action='append', default=[], help='Limit verdicts to this component heading (repeatable)')
    parser.add_argument('--output', type=Path, help='Write JSON here instead of stdout')
    args = parser.parse_args(argv)
    try:
        data = [build_flow(args.folder, lane, args.component) for lane in args.lanes]
    except (ValueError, OSError) as error:
        parser.error(clean(error, args.folder))
    payload = json.dumps(data, ensure_ascii=True, indent=2) + '\n'
    if args.output:
        args.output.write_text(payload, encoding='ascii')
    else:
        sys.stdout.write(payload)


if __name__ == '__main__':
    main()
