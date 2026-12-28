"""Inline the canonical card resolver into the two static HTML entry points.

Run python3 sync_card_images.py after editing tarot-cards.js, or --check in CI.
Keep the source asset published for older cached HTML.
"""
import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PAGES = ("app/index.html", "index.html")
MARKER = '<script data-inline-from="/tarot-cards.js">'
BLOCK = re.compile(re.escape(MARKER) + r'.*?</script>', re.DOTALL)


def sync(check=False):
    source = (ROOT / 'tarot-cards.js').read_bytes().decode('utf-8')
    if '</script' in source.lower():
        raise ValueError('Unsafe closing tag in inline script source')
    embedded = MARKER + '\n' + source.rstrip('\n') + '\n</script>'
    for path in PAGES:
        file = ROOT / path
        original = file.read_bytes().decode('utf-8')
        if len(BLOCK.findall(original)) != 1:
            raise ValueError(f'{path}: expected exactly one inline card resolver')
        updated = BLOCK.sub(lambda _: embedded, original)
        if updated != original:
            if check:
                raise SystemExit(f'{path}: run python3 sync_card_images.py')
            file.write_bytes(updated.encode('utf-8'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    sync(parser.parse_args().check)
