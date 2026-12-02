#!/usr/bin/env python3
"""Find shared normalized source runs; this is a screening tool, not a license audit."""
import argparse
import json
from pathlib import Path
import re
import sys

EXTENSIONS = {'.js', '.jsx', '.ts', '.tsx', '.css', '.html', '.mjs', '.cjs'}


def source_files(paths):
    found = set()
    for value in paths:
        path = Path(value)
        if not path.exists():
            raise ValueError('input does not exist: ' + str(path))
        candidates = [path] if path.is_file() else sorted(path.rglob('*'))
        selected = [p for p in candidates if p.is_file() and p.suffix in EXTENSIONS]
        if not selected:
            raise ValueError('no supported source files: ' + str(path))
        found.update(p.resolve() for p in selected)
    return sorted(found)


def normalize(text):
    # Intentionally a textual heuristic, not a JavaScript or CSS parser.
    text = re.sub(r'/\*.*?\*/|<!--.*?-->', ' ', text, flags=re.S)
    text = re.sub(r'(?m)(^|[^:])//[^\n]*', r'\1 ', text)
    return re.sub(r'\s+', ' ', text).strip().lower()


def compare(candidates, sources, size):
    index = {}
    for path in sources:
        text = normalize(path.read_text(encoding='utf-8'))
        for offset in range(len(text) - size + 1):
            index.setdefault(text[offset:offset + size], (path, offset))
    hits = []
    for path in candidates:
        text = normalize(path.read_text(encoding='utf-8'))
        offset = 0
        while offset <= len(text) - size:
            match = index.get(text[offset:offset + size])
            if match:
                source, source_offset = match
                # Never print protected snippets into a potentially public report.
                hits.append({'candidate': str(path), 'source': str(source),
                             'candidate_offset': offset, 'source_offset': source_offset,
                             'normalized_characters': size})
                offset += size
            else:
                offset += 1
    return hits


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', nargs='+', help='Candidate files or directories')
    parser.add_argument('--src', action='append', required=True,
                        help='Reference file or directory; repeat for multiple sources')
    parser.add_argument('--n', type=int, default=80, help='Minimum normalized run (default: 80)')
    parser.add_argument('--json', action='store_true', help='Write a machine-readable result to stdout')
    args = parser.parse_args(argv)
    if args.n < 1:
        parser.error('--n must be positive')
    try:
        candidates = source_files(args.candidate)
        sources = source_files(args.src)
        if set(candidates) & set(sources):
            raise ValueError('candidate and reference inputs overlap')
        if not any(normalize(p.read_text(encoding='utf-8')) for p in candidates):
            raise ValueError('candidate input is empty after normalization')
        if not any(normalize(p.read_text(encoding='utf-8')) for p in sources):
            raise ValueError('reference input is empty after normalization')
        hits = compare(candidates, sources, args.n)
    except (OSError, UnicodeError, ValueError) as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 2
    result = {'candidate_files': len(candidates), 'source_files': len(sources),
              'threshold': args.n, 'shared_runs': len(hits), 'hits': hits}
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=True))
    else:
        for hit in hits[:50]:
            print('COPY {candidate} offset {candidate_offset} <- {source} offset {source_offset}'.format(**hit))
        print('{} shared run(s) of {}+ normalized characters'.format(len(hits), args.n))
        if len(hits) > 50:
            print('Only the first 50 hits are shown; use --json for all hits.')
    return 1 if hits else 0


if __name__ == '__main__':
    sys.exit(main())
