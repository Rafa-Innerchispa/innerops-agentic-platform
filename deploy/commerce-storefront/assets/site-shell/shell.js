/* Compiled from shell.py; the same menu serves every public InnerChispa page. */
(() => {
  'use strict';
  const data = {"headers": {"es": "<div class=\"ic-header-inner\"><a class=\"ic-brand\" href=\"/\" aria-label=\"InnerChispa · Inicio\"><svg aria-hidden=\"true\" viewBox=\"0 0 64 64\" fill=\"none\"><path d=\"M32 5v54M5 32h54M13 13l38 38M51 13 13 51\" stroke=\"currentColor\" stroke-width=\"2\"/><path d=\"M32 14c2 12 6 16 18 18-12 2-16 6-18 18-2-12-6-16-18-18 12-2 16-6 18-18Z\" fill=\"currentColor\"/></svg><span><strong>InnerChispa<span>.</span></strong><small>TECNOLOGÍA CON PROPÓSITO</small></span></a><nav class=\"ic-nav\" id=\"ic-primary-nav\" aria-label=\"Navegación principal\"><details class=\"ic-products\"><summary>Productos</summary><div class=\"ic-product-menu\"><a href=\"/second-brain/\"><strong>Second Brain</strong><small>Tu empresa aprovecha lo que sabe.</small></a><a href=\"/commerce/access-one.html\"><strong>Access One</strong><small>Accesos y visitas, mejor organizados.</small></a><a href=\"/inneros/\"><strong>InnerOS Connect</strong><small>Tus herramientas, trabajando juntas.</small></a><a href=\"/commerce/solution.html?family=cloud\"><strong>Mini Cloud</strong><small>Un entorno para tus herramientas de IA.</small></a><a href=\"/commerce/solution.html?family=creator\"><strong>CreatorCore</strong><small>De tu idea a una aplicación.</small></a><a href=\"/commerce/solution.html?family=web\"><strong>Web Factory</strong><small>Una web que presente lo mejor de ti.</small></a><a href=\"/commerce/solution.html?family=localai\"><strong>Local AI</strong><small>IA más cerca de tus datos.</small></a><a href=\"/capacitaciones-ia/\"><strong>AI Business Academy</strong><small>Aprender IA para aplicarla.</small></a><a href=\"/commerce/solution.html?family=equipment\"><strong>PC Doctor</strong><small>Equipos, instalación y servicios.</small></a><a href=\"/commerce/solution.html?family=hosting\"><strong>Hosting & Domains</strong><small>La base de tu presencia digital.</small></a><a class=\"ic-all-products\" href=\"/commerce/catalog.html\">Ver todos los productos en la tienda ↗</a></div></details><a href=\"/ecosystem.html\">Ecosistema</a><a href=\"/projects.html\">Proyectos</a><a href=\"/about.html\">Nosotros</a><a href=\"/alliances.html\">Alianzas</a><a href=\"/contact.html\">Contacto</a></nav><div class=\"ic-tools\"><a class=\"ic-store-link\" href=\"/commerce/\">Tienda ↗</a><a class=\"ic-cart\" href=\"/commerce/checkout.html\" hidden>Selección <span id=\"cart-count\">0</span></a><a class=\"ic-language\" href=\"__LANGUAGE_URL__\" hreflang=\"en\">EN</a><button class=\"ic-menu-button\" type=\"button\" aria-controls=\"ic-primary-nav\" aria-expanded=\"false\">Menú</button></div></div>", "en": "<div class=\"ic-header-inner\"><a class=\"ic-brand\" href=\"/en/\" aria-label=\"InnerChispa · Home\"><svg aria-hidden=\"true\" viewBox=\"0 0 64 64\" fill=\"none\"><path d=\"M32 5v54M5 32h54M13 13l38 38M51 13 13 51\" stroke=\"currentColor\" stroke-width=\"2\"/><path d=\"M32 14c2 12 6 16 18 18-12 2-16 6-18 18-2-12-6-16-18-18 12-2 16-6 18-18Z\" fill=\"currentColor\"/></svg><span><strong>InnerChispa<span>.</span></strong><small>TECHNOLOGY WITH PURPOSE</small></span></a><nav class=\"ic-nav\" id=\"ic-primary-nav\" aria-label=\"Main navigation\"><details class=\"ic-products\"><summary>Products</summary><div class=\"ic-product-menu\"><a href=\"/en/second-brain/\"><strong>Second Brain</strong><small>Put your business knowledge to work.</small></a><a href=\"/commerce/en/access-one.html\"><strong>Access One</strong><small>Better organized access and visitors.</small></a><a href=\"/en/inneros/\"><strong>InnerOS Connect</strong><small>Your tools, working together.</small></a><a href=\"/commerce/en/solution.html?family=cloud\"><strong>Mini Cloud</strong><small>A home for your AI tools.</small></a><a href=\"/commerce/en/solution.html?family=creator\"><strong>CreatorCore</strong><small>From your idea to an application.</small></a><a href=\"/commerce/en/solution.html?family=web\"><strong>Web Factory</strong><small>A website that presents your best.</small></a><a href=\"/commerce/en/solution.html?family=localai\"><strong>Local AI</strong><small>AI closer to your data.</small></a><a href=\"/en/ai-training/\"><strong>AI Business Academy</strong><small>Learn AI to put it into practice.</small></a><a href=\"/commerce/en/solution.html?family=equipment\"><strong>PC Doctor</strong><small>Equipment, installation and services.</small></a><a href=\"/commerce/en/solution.html?family=hosting\"><strong>Hosting & Domains</strong><small>The foundation of your digital presence.</small></a><a class=\"ic-all-products\" href=\"/commerce/en/catalog.html\">View all products in the store ↗</a></div></details><a href=\"/en/ecosystem.html\">Ecosystem</a><a href=\"/en/projects.html\">Projects</a><a href=\"/en/about.html\">About</a><a href=\"/en/alliances.html\">Partnerships</a><a href=\"/en/contact.html\">Contact</a></nav><div class=\"ic-tools\"><a class=\"ic-store-link\" href=\"/commerce/en/\">Store ↗</a><a class=\"ic-cart\" href=\"/commerce/en/checkout.html\" hidden>Selection <span id=\"cart-count\">0</span></a><a class=\"ic-language\" href=\"__LANGUAGE_URL__\" hreflang=\"es\">ES</a><button class=\"ic-menu-button\" type=\"button\" aria-controls=\"ic-primary-nav\" aria-expanded=\"false\">Menu</button></div></div>"}};
  const en = document.documentElement.lang.startsWith('en');
  const t = (es, english) => en ? english : es;
  const escape = text => String(text).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const header = document.querySelector('header[data-ic-header]');
  if (!header) return;
  document.body.dataset.icShell = '20261211';
  // Commerce renders its header before this deferred controller. Keep its cart state.
  if (!header.querySelector('.ic-nav')) {
    const oldLanguage = header.querySelector('#language-link')?.getAttribute('href');
    const alternate = document.querySelector(`link[rel=alternate][hreflang=${en?'es':'en'}]`)?.href;
    const languageURL = oldLanguage || alternate || (en ? '/' : '/en/');
    const count = header.querySelector('#cart-count')?.textContent || '0';
    const cart = header.querySelector('.cart-link');
    header.innerHTML = data.headers[en?'en':'es'].replace('__LANGUAGE_URL__', escape(languageURL));
    const newCount = header.querySelector('#cart-count');
    if (newCount) newCount.textContent = count;
    header.querySelector('.ic-cart').hidden = !cart || cart.hidden;
  }
  const menu = header.querySelector('.ic-menu-button');
  const nav = header.querySelector('.ic-nav');
  const products = header.querySelector('.ic-products');
  const close = () => {
    nav.classList.remove('ic-nav-open');
    menu.setAttribute('aria-expanded','false');
    products.open = false;
  };
  menu.addEventListener('click', () => {
    const open = menu.getAttribute('aria-expanded') !== 'true';
    nav.classList.toggle('ic-nav-open',open);
    menu.setAttribute('aria-expanded',String(open));
  });
  nav.addEventListener('click',event => { if(event.target.closest('a')) close(); });
  document.addEventListener('click',event => { if(!header.contains(event.target)) close(); });
  document.addEventListener('keydown',event => {
    if(event.key === 'Escape' && (products.open || nav.classList.contains('ic-nav-open'))) {
      close();
      if(getComputedStyle(menu).display === 'none') products.querySelector('summary').focus();
      else menu.focus();
    }
  });
  for(const link of header.querySelectorAll('a[href]')) {
    const url = new URL(link.href,location.href);
    if(url.origin === location.origin && url.pathname === location.pathname) link.setAttribute('aria-current','page');
  }
  const reduce = matchMedia('(prefers-reduced-motion:reduce)');
  let saved = false;
  try { saved = localStorage.getItem('innerchispa.motion-paused') === 'true'; } catch {}
  const button = document.querySelector('[data-ic-motion]');
  const legacyStoreMotion = document.querySelector('#motion-toggle');
  if (legacyStoreMotion && button) legacyStoreMotion.hidden = true;
  const apply = () => {
    const paused = saved || reduce.matches;
    document.body.classList.toggle('ic-motion-paused',paused);
    if(button) {
      button.setAttribute('aria-pressed',String(paused));
      button.disabled = reduce.matches;
      button.textContent = reduce.matches ? t('Movimiento reducido','Reduced motion') : paused ? t('Reanudar movimiento','Resume motion') : t('Pausar movimiento','Pause motion');
    }
  };
  button?.addEventListener('click', () => {
    saved = !saved;
    try { localStorage.setItem('innerchispa.motion-paused',String(saved)); } catch {}
    apply();
  });
  reduce.addEventListener('change',apply);
  apply();
})();
