"""Patch a captured public website; never rebuild it from an older repository."""
from pathlib import Path
import argparse
import hashlib
import json
import shutil
from shell import compile_assets, default_logo, patch_page, catalog_alias

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
source=ROOT/'source';output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
logo=default_logo();versions=compile_assets(output/'assets/innerchispa-shell',logo)
manifest=json.loads((source/'baseline-manifest.json').read_text(encoding='utf-8'))
entries=[]
for row in manifest['files']:
    rel=row['path'];original=(source/rel).read_bytes()
    if hashlib.sha256(original).hexdigest()!=row['sha256']:raise ValueError('Baseline mismatch: '+rel)
    dest=output/rel;dest.parent.mkdir(parents=True,exist_ok=True)
    if rel.endswith('.html'):
        if rel in ('products.html','solutions.html','en/products.html','en/solutions.html'):
            result=catalog_alias(rel.startswith('en/')).encode('utf-8')
        elif rel in ('founder.html','deck.html'):
            result=catalog_alias(False,target='/about.html' if rel=='founder.html' else '/pitch-deck.html').encode('utf-8')
        elif rel.startswith('commerce/'):
            # The maintained Commerce generator owns its markup and interactions.
            maintained=ROOT.parent/'commerce-storefront'/rel.removeprefix('commerce/')
            result=maintained.read_bytes()
        else:
            en=rel.startswith('en/')
            partner=rel.removeprefix('en/') if en else 'en/'+rel
            # Training has intentionally different ES/EN slugs.
            partner={'capacitaciones-ia/index.html':'en/ai-training/index.html','en/ai-training/index.html':'capacitaciones-ia/index.html'}.get(rel,partner)
            if not (source/partner).exists():partner='index.html' if en else 'en/index.html'
            language_url='/'+partner
            if language_url.endswith('/index.html'):language_url=language_url.removesuffix('index.html')
            result=patch_page(original.decode('utf-8'),en=en,language_url=language_url,logo=logo,versions=versions,home=rel in ('index.html','en/index.html')).encode('utf-8')
        if b'data-ic-shell=' not in result and b'http-equiv="refresh"' not in result:raise ValueError('Missing common shell: '+rel)
        dest.write_bytes(result)
        entries.append({'path':rel,'before_sha256':row['sha256'],'after_sha256':hashlib.sha256(result).hexdigest(),'existed':True})
    elif rel=='commerce/assets/commerce.js':
        result=(ROOT.parent/'commerce-storefront/assets/commerce.js').read_bytes()
        dest.write_bytes(result)
        entries.append({'path':rel,'before_sha256':row['sha256'],'after_sha256':hashlib.sha256(result).hexdigest(),'existed':True})
    else:
        shutil.copyfile(source/rel,dest)
for name in ('shell.css','shell.js'):
    file=output/'assets/innerchispa-shell'/name
    entries.append({'path':file.relative_to(output).as_posix(),'before_sha256':None,'after_sha256':hashlib.sha256(file.read_bytes()).hexdigest(),'existed':False})
# Shared copies accompany future Commerce-only exports too.
commerce=ROOT.parent/'commerce-storefront'
shutil.copytree(commerce/'assets',output/'commerce/assets',dirs_exist_ok=True)
shutil.copyfile(commerce/'config.js',output/'commerce/config.js')
for file in (commerce/'assets/site-shell').glob('*'):
    dest=output/'commerce/assets/site-shell'/file.name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(file,dest)
    entries.append({'path':dest.relative_to(output).as_posix(),'before_sha256':None,'after_sha256':hashlib.sha256(dest.read_bytes()).hexdigest(),'existed':False})
for file in (commerce/'assets/scene').glob('*'):
    dest=output/'commerce/assets/scene'/file.name
    entries.append({'path':dest.relative_to(output).as_posix(),'before_sha256':None,'after_sha256':hashlib.sha256(dest.read_bytes()).hexdigest(),'existed':False})
(output/'release-manifest.json').write_text(json.dumps({'source':'live_sftp_baseline','scope':'InnerChispa HTML and shared brand assets only','files':entries},indent=2),encoding='utf-8')
print(f'{sum(x["path"].endswith(".html") for x in entries)} HTML pages share one navigation; {len(entries)} scoped publication files')
