"""Protect page content/forms while repairing the global navigation."""
from pathlib import Path
import argparse,json,re,hashlib
ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser();parser.add_argument('candidate',type=Path);args=parser.parse_args()
manifest=json.loads((args.candidate/'release-manifest.json').read_text(encoding='utf-8'))
edited={'index.html','en/index.html','projects.html','en/projects.html','products.html','en/products.html','solutions.html','en/solutions.html','founder.html','deck.html'}
count=0
for row in manifest['files']:
    path=row['path'];candidate=(args.candidate/path).read_bytes()
    assert hashlib.sha256(candidate).hexdigest()==row['after_sha256'],path
    if not path.endswith('.html'):continue
    source=(ROOT/'source'/path).read_bytes().decode('utf-8');after=candidate.decode('utf-8')
    # Form fields, action, validation, consent and submitted payload remain owned by original pages.
    assert re.findall(r'<form\b.*?</form>',source,re.S)==re.findall(r'<form\b.*?</form>',after,re.S),f'Form changed: {path}'
    if path not in edited:
        original_main=re.search(r'<main\b.*?</main>',source,re.S)
        next_main=re.search(r'<main\b.*?</main>',after,re.S)
        assert original_main and next_main and original_main.group()==next_main.group(),f'Unexpected content change: {path}'
    if path in ('index.html','en/index.html'):
        for marker in re.findall(r'<meta\b[^>]*(?:verification|site-verification)[^>]*>',source,re.I):
            assert marker in after,'Verification meta removed'
    count+=1
print(f'{count} HTML pages checked: forms preserved, content changes scoped, verification metadata retained')
