/* Compiled from shell.py; the same menu serves every public InnerChispa page. */
(() => {
  'use strict';
  const data = __IC_DATA__;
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
