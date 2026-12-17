"""Build ES/EN storefront entry points; never copies catalog or prices."""
from pathlib import Path
import argparse,hashlib,json,shutil
ROOT=Path(__file__).resolve().parent
def version(file): return hashlib.sha256((ROOT/file).read_bytes()).hexdigest()[:12]
for lang in ('es','en'):
 en=lang=='en';target=ROOT/('en' if en else '');target.mkdir(exist_ok=True)
 prefix='../' if en else ''
 for view in ('index','catalog','product','checkout','compare','confirmation','guide','access-one','solution'):
  page='solution' if view=='access-one' else view
  title='Technology for your next possibility' if en else 'Tecnología para tu próxima posibilidad'
  description='Explore software, AI, connected buildings, equipment and services.' if en else 'Explora software, IA, edificios conectados, equipos y servicios.'
  url=f'https://innerchispa.us/commerce/{"en/" if en else ""}{"" if view=="index" else view+".html"}'
  body=f'''<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · InnerChispa Commerce</title><meta name="description" content="Software, AI, connected buildings, equipment and services · InnerChispa Commerce"><meta name="theme-color" content="#0b0b15"><meta name="referrer" content="strict-origin-when-cross-origin"><link rel="canonical" href="{url}"><link rel="alternate" hreflang="es" href="https://innerchispa.us/commerce/{view}.html"><link rel="alternate" hreflang="en" href="https://innerchispa.us/commerce/en/{view}.html"><link rel="stylesheet" href="{prefix}assets/store.css?v={version('assets/store.css')}"><script defer src="{prefix}config.js?v={version('config.js')}"></script><script defer src="{prefix}assets/products.js?v={version('assets/products.js')}"></script><script defer src="{prefix}assets/commerce.js?v={version('assets/commerce.js')}"></script><link rel="stylesheet" href="{prefix}assets/inquiry.css?v={version('assets/inquiry.css')}"><script defer src="{prefix}assets/inquiry.js?v={version('assets/inquiry.js')}"></script></head><body data-view="{page}" data-lang="{lang}" data-assets="{prefix}assets/media/" data-family="{'buildings' if view=='access-one' else ''}"><a class="skip" href="#main">{'Skip to content' if en else 'Ir al contenido'}</a><header id="site-header"></header><p class="environment wrap" id="environment" hidden></p><main id="main" tabindex="-1"><div class="wrap loading" role="status">{'Connecting your possibilities…' if en else 'Conectando tus posibilidades…'}</div></main><footer id="site-footer"></footer><div id="toast" class="toast" role="status" hidden></div><dialog id="config-dialog" aria-labelledby="config-title"><button class="dialog-close" type="button" aria-label="{'Close' if en else 'Cerrar'}">×</button><p class="eyebrow">{'BUILT FOR YOUR CONTEXT' if en else 'HECHO PARA TU CONTEXTO'}</p><h2 id="config-title"></h2><p id="config-intro"></p><form id="config-form"><div id="config-fields" class="form-grid"></div><label>{'Reference solution' if en else 'Solución de referencia'}<select id="config-product" required></select></label><p class="small muted">{'Your selection helps prepare a proposal. The seller confirms scope and price.' if en else 'Tu selección ayuda a preparar la propuesta. El vendedor confirma el alcance y el precio.'}</p><button id="config-submit" class="button primary" type="submit">{'Add to my selection' if en else 'Añadir a mi selección'} ↗</button><p id="config-status" role="status"></p></form></dialog><noscript><div class="wrap">{'Enable JavaScript to browse the catalog.' if en else 'Activa JavaScript para consultar el catálogo.'} <a href="https://innerchispa.us/contact.html">Contacto / Contact</a></div></noscript></body></html>'''
  if view=='confirmation':
   receipt_version=version('assets/stripe-receipt.js')
   body=body.replace('</head>',f'<script defer src="{prefix}assets/stripe-receipt.js?v={receipt_version}"></script></head>')
  body=body.replace('Software, AI, connected buildings, equipment and services · InnerChispa Commerce',description)
  (target/(view+'.html')).write_text(body,encoding='utf-8',newline='\n')
# Keep the shared website navigation in all future Commerce-only builds.
import importlib.util
shell_path=ROOT.parent/'innerchispa-site/shell.py'
if shell_path.exists():
 spec=importlib.util.spec_from_file_location('innerchispa_brand_shell',shell_path)
 shell=importlib.util.module_from_spec(spec);spec.loader.exec_module(shell)
 logo=shell.default_logo();versions=shell.compile_assets(ROOT/'assets/site-shell',logo)
 for target in [*ROOT.glob('*.html'),*ROOT.glob('en/*.html')]:
  en=target.parent.name=='en'
  partner=('../' if en else 'en/')+target.name
  source=target.read_bytes().decode('utf-8')
  target.write_bytes(shell.patch_page(source,en=en,language_url=partner,logo=logo,versions=versions,commerce=True,asset_base='/commerce/assets/site-shell').encode('utf-8'))
  if target.name=='index.html':
   target.write_bytes(shell.install_home_scene(target.read_bytes().decode('utf-8')).encode('utf-8'))
 shutil.copytree(ROOT.parent/'innerchispa-site/scene',ROOT/'assets/scene',dirs_exist_ok=True)
print('18 ES/EN entry points generated with shared InnerChispa navigation')

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--export',type=Path)
args=parser.parse_args()
if args.export:
 out=args.export.resolve();out.mkdir(parents=True,exist_ok=True)
 files=[*ROOT.glob('*.html'),ROOT/'config.js',*ROOT.glob('en/*.html'),*[p for p in (ROOT/'assets').rglob('*') if p.is_file()]]
 manifest=[]
 for file in files:
  relative=file.relative_to(ROOT);dest=out/relative;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(file,dest)
  manifest.append({'path':relative.as_posix(),'bytes':dest.stat().st_size,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest()})
 (out/'manifest.json').write_text(json.dumps({'scope':'static_frontend_only','files':manifest},indent=2),encoding='utf-8')
 print(f'Exported {len(manifest)} runtime files; no catalog, tests, private config or backend')
