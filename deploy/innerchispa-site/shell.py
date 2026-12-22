"""One brand shell; patch current live HTML without rebuilding its content."""
from pathlib import Path
import hashlib
import html
import json
import re

ROOT = Path(__file__).resolve().parent
PRODUCTS = [
    ('Second Brain','/second-brain/','/en/second-brain/','Tu empresa aprovecha lo que sabe.','Put your business knowledge to work.'),
    ('Access One','/commerce/access-one.html','/commerce/en/access-one.html','Accesos y visitas, mejor organizados.','Better organized access and visitors.'),
    ('InnerOS Connect','/inneros/','/en/inneros/','Tus herramientas, trabajando juntas.','Your tools, working together.'),
    ('Mini Cloud','/commerce/solution.html?family=cloud','/commerce/en/solution.html?family=cloud','Un entorno para tus herramientas de IA.','A home for your AI tools.'),
    ('CreatorCore','/commerce/solution.html?family=creator','/commerce/en/solution.html?family=creator','De tu idea a una aplicación.','From your idea to an application.'),
    ('Web Factory','/commerce/solution.html?family=web','/commerce/en/solution.html?family=web','Una web que presente lo mejor de ti.','A website that presents your best.'),
    ('Local AI','/commerce/solution.html?family=localai','/commerce/en/solution.html?family=localai','IA más cerca de tus datos.','AI closer to your data.'),
    ('AI Business Academy','/capacitaciones-ia/','/en/ai-training/','Aprender IA para aplicarla.','Learn AI to put it into practice.'),
    ('PC Doctor','/commerce/solution.html?family=equipment','/commerce/en/solution.html?family=equipment','Equipos, instalación y servicios.','Equipment, installation and services.'),
    ('Hosting & Domains','/commerce/solution.html?family=hosting','/commerce/en/solution.html?family=hosting','La base de tu presencia digital.','The foundation of your digital presence.'),
]


def header_inner(en=False, language_url='__LANGUAGE_URL__', logo=''):
    t = lambda es, english: english if en else es
    prefix = '/en/' if en else '/'
    store = '/commerce/en/' if en else '/commerce/'
    links = [('Ecosistema','Ecosystem','ecosystem.html'),('Proyectos','Projects','projects.html'),
             ('Nosotros','About','about.html'),('Alianzas','Partnerships','alliances.html'),
             ('Contacto','Contact','contact.html')]
    products = ''.join(f'<a href="{html.escape(p[2] if en else p[1],quote=True)}"><strong>{p[0]}</strong><small>{p[4] if en else p[3]}</small></a>' for p in PRODUCTS)
    return f'''<div class="ic-header-inner"><a class="ic-brand" href="{prefix}" aria-label="InnerChispa · {t('Inicio','Home')}">{logo}<span><strong>InnerChispa<span>.</span></strong><small>{t('TECNOLOGÍA CON PROPÓSITO','TECHNOLOGY WITH PURPOSE')}</small></span></a><nav class="ic-nav" id="ic-primary-nav" aria-label="{t('Navegación principal','Main navigation')}"><details class="ic-products"><summary>{t('Productos','Products')}</summary><div class="ic-product-menu">{products}<a class="ic-all-products" href="{store}catalog.html">{t('Ver todos los productos en la tienda','View all products in the store')} ↗</a></div></details>{''.join(f'<a href="{prefix+p[2]}">{p[1] if en else p[0]}</a>' for p in links)}<a href="https://inicio.pcdoctor.ai" target="_blank" rel="noopener">{t("Accesos","Access")} ↗</a></nav><div class="ic-tools"><a class="ic-store-link" href="{store}">{t('Tienda','Store')} ↗</a><a class="ic-cart" href="{store}checkout.html" hidden>{t('Selección','Selection')} <span id="cart-count">0</span></a><a class="ic-language" href="{html.escape(language_url,quote=True)}" hreflang="{'es' if en else 'en'}">{'ES' if en else 'EN'}</a><button class="ic-menu-button" type="button" aria-controls="ic-primary-nav" aria-expanded="false">{t('Menú','Menu')}</button></div></div>'''


def utility(en=False):
    prefix = '/en/' if en else '/'
    store = '/commerce/en/' if en else '/commerce/'
    t = lambda es, english: english if en else es
    return f'''<aside class="ic-utility" id="ic-site-utility" aria-label="{t('Enlaces del sitio y movimiento','Site links and motion')}"><div class="ic-utility-links"><a href="{prefix}">{t('Inicio','Home')}</a><a href="{store}catalog.html">{t('Productos','Products')}</a><a href="{store}">{t('Tienda InnerChispa Commerce','InnerChispa Commerce store')} ↗</a><a href="{prefix}living-lab.html">Living Lab</a><a href="{prefix}contact.html">{t('Contacto','Contact')}</a></div><button class="ic-motion-button" data-ic-motion type="button" aria-pressed="false">{t('Pausar movimiento','Pause motion')}</button></aside>'''


def home_products(en=False):
    t = lambda es, english: english if en else es
    store = '/commerce/en/' if en else '/commerce/'
    brain = '/en/second-brain/' if en else '/second-brain/'
    cards = [('Second Brain',brain,'/assets/second-brain-commercial/neural-brain-v1.webp',t('Que lo que sabes no se pierda.','Keep what your business knows.'),t('Conecta documentos, procedimientos y experiencia para que tu equipo encuentre respuestas con fuentes.','Connect documents, procedures and experience so your team can find answers with sources.')),
             ('Access One',store+'access-one.html','/commerce/assets/media/ecosystem.webp',t('Recibe mejor. Organiza cada acceso.','A better welcome. Organized access.'),t('Residentes, visitas y credenciales en un recorrido claro para la recepción de tu edificio.','Residents, visitors and credentials in a clear process for your building’s reception.'))]
    more=''.join(f'<a href="{p[2] if en else p[1]}"><strong>{p[0]}</strong><span>{p[4] if en else p[3]}</span></a>' for p in PRODUCTS[2:8])
    return f'''<section class="ic-home-products" id="productos"><div class="ic-home-heading"><div><p class="eyebrow">{t('PRODUCTOS PARA TU EMPRESA','PRODUCTS FOR YOUR BUSINESS')}</p><h2>{t('Elige por dónde empezar.','Choose where to start.')}</h2></div><a href="{store}catalog.html">{t('Ver todos los productos','View all products')} ↗</a></div><div class="ic-home-stars">{''.join(f'<a class="ic-home-star" href="{url}"><img src="{image}" width="900" height="430" loading="lazy" alt="{html.escape(t("Ilustración conceptual de ","Conceptual illustration for ")+name)}"><div class="ic-home-star-copy"><p class="eyebrow">{name}</p><h3>{headline}</h3><p>{intro}</p><span>{t("Conocer el producto","Discover the product")} ↗</span></div></a>' for name,url,image,headline,intro in cards)}</div><div class="ic-more-products">{more}</div></section>'''


def simplify_home(source, en):
    """Keep the existing hero art and founder evidence; move depth to existing pages."""
    t=lambda es,english:english if en else es
    main=re.search(r'<main\b[^>]*>.*?</main>',source,re.S)
    if not main:raise ValueError('Home main missing')
    sections=re.findall(r'<section\b[^>]*>.*?</section>',main.group(),re.S)
    hero=next(s for s in sections if 'class="home-hero"' in s)
    hero=re.sub(r'<h1>.*?</h1>',f'<h1>{t("Tecnología que<br><em>simplifica tu trabajo.</em>","Technology that<br><em>simplifies your work.</em>")}</h1>',hero,count=1,flags=re.S)
    hero=re.sub(r'<p class="lead">.*?</p>',f'<p class="lead">{t("Ayudamos a tu empresa a organizar su información, mejorar sus accesos y aprovechar la inteligencia artificial.","We help your business organize its knowledge, manage access and put artificial intelligence to work.")}</p>',hero,count=1,flags=re.S)
    hero=re.sub(r'<div class="actions">.*?</div>',f'<div class="actions"><a class="button" href="#productos">{t("Descubrir productos","Discover products")} ↗</a><a class="button secondary" href="{"/en/contact.html" if en else "/contact.html"}">{t("Hablar con nosotros","Talk to us")} ↗</a></div>',hero,count=1,flags=re.S)
    founder=next(s for s in sections if 'founder-grid' in s)
    founder=re.sub(r'<div class="tech-strip">.*?</div>','',founder,flags=re.S)
    cta=next(s for s in sections if 'class="cta"' in s)
    cta=re.sub(r'<h2>.*?</h2>',f'<h2>{t("Cuéntanos qué necesitas resolver.","Tell us what you need to solve.")}</h2>',cta,count=1,flags=re.S)
    steps=[(t('Nos cuentas tu necesidad','Tell us what you need'),t('Empezamos por tu trabajo y el problema que quieres resolver.','Start with your work and the problem you want to solve.')),
           (t('Definimos una propuesta','Agree on a proposal'),t('Acordamos alcance, precio y condiciones antes de contratar.','Agree on scope, price and terms before you commit.')),
           (t('Lo ponemos en marcha','Put it into practice'),t('Implementación y acompañamiento según el servicio acordado.','Implementation and guidance within the agreed service.'))]
    process=f'<section class="ic-process"><p class="eyebrow">{t("CÓMO EMPEZAR","HOW TO START")}</p><h2>{t("Un siguiente paso claro.","A clear next step.")}</h2><div>{"".join(f"<article><span>0{n+1}</span><h3>{title}</h3><p>{text}</p></article>" for n,(title,text) in enumerate(steps))}</div></section>'
    content='<main id="main">'+hero+home_products(en)+process+founder+cta+'</main>'
    return source[:main.start()]+content+source[main.end():]


def catalog_alias(en=False, target=None):
    target=target or ('/commerce/en/catalog.html' if en else '/commerce/catalog.html')
    label='Continue to InnerChispa' if en else 'Continuar en InnerChispa'
    return f'<!doctype html><html lang="{"en" if en else "es"}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{label} · InnerChispa</title><link rel="canonical" href="https://www.innerchispa.us{target}"><meta http-equiv="refresh" content="0;url={target}"></head><body><main><h1>{label}</h1><p><a href="{target}">{label} ↗</a></p></main></body></html>'


def compile_assets(output, logo):
    output.mkdir(parents=True,exist_ok=True)
    css=(ROOT/'shell.css').read_text(encoding='utf-8').encode('utf-8')
    data={'headers':{'es':header_inner(logo=logo),'en':header_inner(True,logo=logo)}}
    js=(ROOT/'shell.js').read_text(encoding='utf-8').replace('__IC_DATA__',json.dumps(data,ensure_ascii=False)).encode()
    (output/'shell.css').write_bytes(css);(output/'shell.js').write_bytes(js)
    return {key:hashlib.sha256(value).hexdigest()[:12] for key,value in [('css',css),('js',js)]}


def default_logo():
    home=(ROOT/'source/index.html').read_bytes().decode('utf-8')
    return re.search(r'<svg\b.*?</svg>',home,re.S).group()


def install_home_scene(source):
    """Load 3D only on the two brand homes and the two Commerce homes."""
    version=hashlib.sha256(b''.join((ROOT/'scene'/name).read_bytes() for name in ('scene.js','scene.css','three-runtime.js'))).hexdigest()[:12]
    tags=f'<link rel="stylesheet" href="/commerce/assets/scene/scene.css?v={version}"><script type="module" src="/commerce/assets/scene/scene.js?v={version}"></script>'
    return source.replace('</head>',tags+'</head>',1)


def patch_page(source, *, en, language_url, logo, versions, home=False, commerce=False, asset_base='/assets/innerchispa-shell'):
    if 'data-ic-shell=' in source:
        raise ValueError('Already patched; use the captured live baseline')
    match=re.search(r'<header\b[^>]*>.*?</header>',source,flags=re.S|re.I)
    header=f'<header id="site-header" class="site-header" data-ic-header="20261211">{header_inner(en,language_url,logo)}</header>'
    # Do not replace a product section header: only a genuine site navigation.
    if match and ('<nav' in match.group() or 'site-header' in match.group()):
        source=source[:match.start()]+header+source[match.end():]
    else:
        source=re.sub(r'(<body\b[^>]*>)',lambda m:m.group()+header,source,count=1,flags=re.I)
    source=re.sub(r'<body\b', '<body data-ic-shell="20261211"',source,count=1,flags=re.I)
    css=f'<link rel="stylesheet" href="{asset_base}/shell.css?v={versions["css"]}">'
    js=f'<script defer src="{asset_base}/shell.js?v={versions["js"]}"></script>'
    source=source.replace('</head>',css+js+'</head>',1)
    # Defer order is important: shared navigation runs after Commerce's renderer.
    source=source.replace(js,'',1).replace('</head>',js+'</head>',1)
    source=source.replace('</body>',utility(en)+'</body>',1)
    if home:
        source=simplify_home(source,en)
        source=install_home_scene(source)
    if re.search(r'<h1>Lo que construimos|<h1>What we build',source):
        title='Projects and research.' if en else 'Proyectos e investigación.'
        source=re.sub(r'<h1>.*?</h1>',f'<h1>{title}</h1>',source,count=1,flags=re.S)
        intro=('Explore developments, prototypes and research from our ecosystem. To find a solution for your business, visit the store.' if en else 'Explora desarrollos, prototipos y líneas de investigación del ecosistema. Para encontrar una solución para tu empresa, visita la tienda.')
        source=re.sub(r'<p class="lead">.*?</p>',f'<p class="lead">{intro}</p>',source,count=1,flags=re.S)
    return source
