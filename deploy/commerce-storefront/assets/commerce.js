/* Catalog, prices and permissions belong to the existing Commerce API. */
(() => {
  "use strict";
  const cfg = window.INNEROS_COMMERCE || {},
    en = document.body.dataset.lang === "en",
    t = (es, english) => (en ? english : es),
    $ = (s) => document.querySelector(s),
    assets = document.body.dataset.assets,
    view = document.body.dataset.view,
    params = new URLSearchParams(location.search);
  const esc = (x) =>
    String(x ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
  const brands = ["innerchispa", "pcdoctor", "creatorcore"];
  const requestedBrand = params.get("brand");
  if (brands.includes(requestedBrand))
    sessionStorage.setItem("commerce.brand", requestedBrand);
  const channel = brands.includes(sessionStorage.getItem("commerce.brand"))
    ? sessionStorage.getItem("commerce.brand")
    : "innerchispa";
  const sellers = {
    ent_innerchispa: "InnerChispa LLC",
    ent_pcdoctor: "PC Doctor Ecuador",
  };
  const families = [
    [
      "buildings",
      "Access One",
      t("Un edificio, mejor conectado.", "A better connected building."),
      "ecosystem.webp",
    ],
    [
      "brain",
      "Second Brain",
      t("Tu conocimiento, con memoria.", "Give your knowledge a memory."),
      "brain.webp",
    ],
    [
      "connect",
      "InnerOS Connect",
      t("Tus herramientas. Un mismo flujo.", "Your tools. One connected flow."),
      "family-connect.svg?v=20261217-motion",
    ],
    [
      "cloud",
      "Mini Cloud",
      t("Espacio para lo que crece.", "Room for what grows next."),
      "family-cloud.svg?v=20261217-motion",
    ],
    [
      "creator",
      "CreatorCore",
      t("De la idea a una aplicación.", "From idea to application."),
      "family-creator.svg?v=20261217-motion",
    ],
    [
      "web",
      "Web Factory",
      t("Una web que trabaja contigo.", "A website that works with you."),
      "family-web.svg?v=20261217-motion",
    ],
    [
      "localai",
      "Local AI",
      t("IA cerca de tus datos.", "AI close to your data."),
      "family-localai.svg?v=20261217-motion",
    ],
    [
      "academy",
      "AI Business Academy",
      t("Aprende. Aplica. Avanza.", "Learn. Apply. Move forward."),
      "family-academy.svg?v=20261217-motion",
    ],
    [
      "equipment",
      t("PC Doctor · Servicios técnicos", "PC Doctor · Technical services"),
      t("Infraestructura, redes, seguridad y soporte.", "Infrastructure, networks, security and support."),
      "family-equipment.svg?v=20261217-motion",
    ],
    [
      "hosting",
      t("Hosting y servicios administrados", "Hosting & managed services"),
      t("Tu presencia, bien acompañada.", "Your presence, well supported."),
      "family-hosting.svg?v=20261217-motion",
    ],
  ];
  const family = (id) => families.find((f) => f[0] === id) || families[8],
    brandFamilyIds = {
      pcdoctor: new Set(["brain", "creator", "web", "equipment", "localai"]),
      creatorcore: new Set(["creator", "web"]),
    },
    familyAllowed = (f) =>
      channel === "innerchispa" ||
      !brandFamilyIds[channel] ||
      brandFamilyIds[channel].has(f[0]),
    perm = (i, k) => i?.permissions?.[k] === true;
  function classify(i) {
    const s = [i.family, i.sku, i.title].join(" ");
    if (i.family === "web" || /^SKU-WEB-/i.test(String(i.sku || "")))
      return "web";
    if (/BUILDINGS|ACCESS.ONE|DS-K|EDIFICIO/i.test(s)) return "buildings";
    if (
      /SECOND.BRAIN|SKU-SB-|PERSONAL.BRAIN/i.test(s) &&
      !/MINI.CLOUD/i.test(s)
    )
      return "brain";
    if (/MINI.CLOUD/i.test(s)) return "cloud";
    if (/CONNECT/i.test(s)) return "connect";
    if (
      /WEB.FACTORY|WEB.INTELLIGENCE|WEB-LAUNCH|LANDING|PÁGINA.WEB|TIENDA.VIRTUAL/i.test(
        s,
      )
    )
      return "web";
    if (/CREATOR|DESARROLLO.APP|AUTOMATIZACI|SOFTWARE|DEVOS|VOICEOPS/i.test(s))
      return "creator";
    if (/LOCAL.AI|PRIVATE.AI|WORKSTATION|SERVIDOR.IA|IA.PRIVADA/i.test(s))
      return "localai";
    if (/ACADEMY|EDU-|CAPACIT|TALLER|TRAINING|CURSO/i.test(s)) return "academy";
    if (/HOST|DOM-|DOMINIO|DOMAIN|DNS/i.test(s)) return "hosting";
    return "equipment";
  }
  function stored(storage, key, fallback) {
    try {
      return JSON.parse(storage.getItem(key)) || fallback;
    } catch {
      return fallback;
    }
  }
  const cartKey = "innerchispa.commerce.cart.v2",
    receiptKey = "innerchispa.commerce.receipts.v2";
  let cart = stored(localStorage, cartKey, []).filter(
      (x) =>
        typeof x?.sku === "string" &&
        ["order", "quote"].includes(x.intent) &&
        sellers[x.seller] &&
        Number.isInteger(x.quantity) &&
        x.quantity > 0 &&
        x.quantity <= 99,
    ),
    compare = stored(sessionStorage, "commerce.compare", [])
      .filter((x) => typeof x === "string")
      .slice(0, 4),
    items = [],
    methods = {},
    available = false,
    busy = false;
  const item = (sku) => items.find((i) => i.sku === sku),
    receipts = () => stored(sessionStorage, receiptKey, []),
    saveReceipts = (rows) =>
      sessionStorage.setItem(receiptKey, JSON.stringify(rows));
  const name = (i) => (en && i.title_en ? i.title_en : i.title);
  function persist() {
    localStorage.setItem(cartKey, JSON.stringify(cart));
    $("#cart-count").textContent = String(
      cart.reduce((n, x) => n + x.quantity, 0),
    );
  }
  function toast(s) {
    $("#toast").textContent = s;
    $("#toast").hidden = false;
    setTimeout(() => ($("#toast").hidden = true), 3000);
  }
  function price(i) {
    if (!perm(i, "can_place_order") || i.price_tbd || i.unit_price == null)
      return t("Propuesta a tu medida", "A proposal for your needs");
    const n = Number(i.unit_price);
    if (!Number.isFinite(n)) return t("Consultar", "Enquire");
    try {
      return (
        new Intl.NumberFormat(en ? "en-US" : "es-EC", {
          style: "currency",
          currency: i.currency,
        }).format(n) +
        (i.subscription_interval === "month"
          ? t(" / mes", " / month")
          : i.subscription_interval === "year"
            ? t(" / año", " / year")
            : "")
      );
    } catch {
      return t("Consultar", "Enquire");
    }
  }
  async function api(path, options = {}) {
    if (cfg.contactOnly && options.method && options.method !== "GET") {
      const error = Error(
        t(
          "Contacta con nosotros para preparar tu propuesta.",
          "Contact us to prepare your proposal.",
        ),
      );
      error.status = 403;
      throw error;
    }
    const ctrl = new AbortController(),
      timer = setTimeout(() => ctrl.abort(), options.method ? 20000 : 10000);
    try {
      const url = new URL(
        String(cfg.apiBase || "").replace(/\/$/, "") + path,
        location.origin,
      );
      if (url.origin !== location.origin && url.protocol !== "https:")
        throw Error("origin");
      const r = await fetch(url, {
        ...options,
        signal: ctrl.signal,
        credentials: "omit",
        headers: { Accept: "application/json", ...(options.headers || {}) },
      });
      const d = await r.json();
      if (!r.ok || d.ok === false) {
        const e = Error(
          t(
            "No se pudo completar la solicitud. Revisa los datos o contáctanos.",
            "We could not complete the request. Check your details or contact us.",
          ),
        );
        e.status = r.status;
        throw e;
      }
      return d;
    } finally {
      clearTimeout(timer);
    }
  }
  async function load() {
    if (cfg.contactOnly) {
      items = [];
      available = true;
      methods = {};
      return;
    }
    const results = await Promise.allSettled(
      Object.keys(sellers).map(async (seller) => {
        const d = await api(
          "/api/commerce/catalog/" +
            seller +
            "?storefront=true&channel=" +
            encodeURIComponent(channel),
        );
        if (!Array.isArray(d.items)) throw Error("catalog");
        return d.items
          .filter(
            (i) => i && typeof i.sku === "string" && perm(i, "can_publish"),
          )
          .map((i) => ({ ...i, seller_entity: seller, familyId: classify(i) }));
      }),
    );
    items = results.flatMap((r) => (r.status === "fulfilled" ? r.value : []));
    available = results.some((r) => r.status === "fulfilled");
    try {
      methods = await api("/api/commerce/payment-methods");
    } catch {
      methods = {};
    }
  }
  function action(i) {
    const intent = perm(i, "can_place_order")
      ? "order"
      : perm(i, "can_request_quote")
        ? "quote"
        : null;
    return intent
      ? `<button class="button ${intent === "order" ? "primary" : "secondary"} compact" data-add="${esc(i.sku)}" data-intent="${intent}">${intent === "order" ? t("Añadir pedido", "Add to order") : t("Solicitar propuesta", "Request proposal")} ↗</button>`
      : `<a class="button secondary" href="https://innerchispa.us/contact.html">${t("Consultar", "Enquire")} ↗</a>`;
  }
  function card(i) {
    const f = family(i.familyId);
    return `<article class="product-card"><a class="product-art" href="product.html?sku=${encodeURIComponent(i.sku)}"><img src="${assets + f[3]}" width="600" height="340" loading="lazy" alt="${esc(t("Ilustración conceptual de ", "Conceptual illustration for ") + f[1])}"><span class="tag">${perm(i, "can_place_order") ? t("Pedido disponible", "Orders available") : t("A tu medida", "Tailored to you")}</span></a><div class="product-info"><p class="eyebrow">${esc(f[1])}</p><h3><a href="product.html?sku=${encodeURIComponent(i.sku)}">${esc(name(i))}</a></h3><p class="seller">${esc(sellers[i.seller_entity])}</p><p class="price">${esc(price(i))}</p><div class="card-actions">${action(i)}<button class="compare-check" data-compare="${esc(i.sku)}" aria-pressed="${compare.includes(i.sku)}" aria-label="${esc(t("Comparar ", "Compare ") + name(i))}">⇄</button></div></div></article>`;
  }
  function empty() {
    return `<div class="empty"><p class="eyebrow">${t("HABLEMOS DE LO QUE NECESITAS", "LET’S TALK ABOUT WHAT YOU NEED")}</p><h3>${t("Tu próxima solución empieza con una conversación.", "Your next solution starts with a conversation.")}</h3><p>${available ? t("Estamos preparando la selección disponible para esta categoría.", "We are preparing the available selection for this category.") : t("No pudimos cargar el catálogo. Puedes contarnos lo que necesitas.", "We could not load the catalog. Tell us what you need.")}</p><a class="button secondary" href="https://innerchispa.us/contact.html">${t("Contactar con InnerChispa", "Contact InnerChispa")} ↗</a></div>`;
  }
  function tile(f, index) {
    return `<a class="family-tile f-${f[0]}" href="catalog.html?family=${f[0]}"><div><p class="eyebrow">0${index + 1} / ${t("EXPLORA", "EXPLORE")}</p><h3>${esc(f[1])}</h3><p>${esc(f[2])}</p></div><img src="${assets + f[3]}" width="560" height="320" loading="lazy" alt=""><span class="tile-arrow" aria-hidden="true">↗</span></a>`;
  }
  const main = $("main");
  function featured() {
    const result = [];
    for (const f of families) {
      const i = items.find((x) => x.familyId === f[0]);
      if (i) result.push(i);
    }
    return result.slice(0, 6);
  }
  const stories = window.COMMERCE_STORIES(t);
  const icons = {
    brain:
      '<path d="M12 4c-5-4-10 3-6 6-4 3-1 9 4 7l2 3m0-16v16m0-16c5-4 10 3 6 6 4 3 1 9-4 7l-2 3M7 9l3 2m7-2-3 2"/>',
    buildings:
      '<path d="M5 21V3h14v18M9 7h2m2 0h2M9 11h2m2 0h2m-6 10v-6h6v6M3 21h18"/>',
    connect: '<path d="M9 8H7a4 4 0 0 0 0 8h3m5-8h2a4 4 0 0 1 0 8h-3M8 12h8"/>',
    cloud:
      '<path d="M6 18a5 5 0 0 1-1-10 7 7 0 0 1 13-1 5 5 0 0 1 0 11H6Zm3-5h6m-3-3v6"/>',
    creator: '<path d="m8 6-6 6 6 6m8-12 6 6-6 6M14 3l-4 18"/>',
    web: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M2 9h20M6 6.5h1m2 0h1m-4 7h5m-5 3h9"/>',
    localai:
      '<rect x="5" y="5" width="14" height="14" rx="3"/><path d="M9 9h6v6H9zM9 1v4m6-4v4M9 19v4m6-4v4M1 9h4m-4 6h4m14-6h4m-4 6h4"/>',
    academy: '<path d="m2 8 10-5 10 5-10 5L2 8Zm4 3v7c4 3 8 3 12 0v-7m4-3v9"/>',
    equipment:
      '<path d="m14 4 3 3-7 7-3-3 7-7Zm-7 7-4 4 6 6 4-4M17 7l4-4m-4 11 5 5-3 3-5-5"/>',
    hosting:
      '<rect x="3" y="3" width="18" height="7" rx="2"/><rect x="3" y="14" width="18" height="7" rx="2"/><path d="M7 6h1m-1 11h1m5-11h5m-5 11h5"/>',
  };
  function icon(id) {
    return `<svg class="solution-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">${icons[id]}</svg>`;
  }
  function storyUrl(id) {
    return id === "buildings"
      ? "access-one.html"
      : "solution.html?family=" + id;
  }
  const plain = window.COMMERCE_PLAIN(t);
  const brandNames = {innerchispa:"InnerChispa",pcdoctor:"PCDoctor.ai",creatorcore:"CreatorCore"};
  const brandContext = () => `<p class="brand-context">${t("Catálogo compartido · Llegaste desde ","Shared catalog · You arrived from ")}${esc(brandNames[channel])}</p>`;
  function discoveryCard(f, featured = false) {
    const d = stories[f[0]];
    return `<a class="discovery-card ${featured ? "discovery-star" : ""}" href="${storyUrl(f[0])}"><div class="discovery-art"><img src="${assets + f[3]}" width="800" height="450" loading="lazy" alt=""><span class="discovery-symbol">${icon(f[0])}</span></div><div class="discovery-copy"><p class="eyebrow">${esc(f[1])}</p><p class="product-kind">${esc(plain[f[0]].kind)}</p><h3>${esc(d.headline)}</h3><p>${esc(plain[f[0]].what)}</p><span class="text-link">${t("Conocer el producto", "Discover the product")} <span aria-hidden="true">↗</span></span></div></a>`;
  }
  function home() {
    if (channel !== "innerchispa") return showcase();
    main.innerHTML = `<section class="hero wrap"><div class="hero-copy"><p class="eyebrow"><span class="pulse"></span> ${t("PRODUCTOS INNERCHISPA", "INNERCHISPA PRODUCTS")}</p><h1>${t("Trabaja mejor.<br><em>Llega más lejos.</em>", "Work better.<br><em>Go further.</em>")}</h1><p class="hero-lead">${t("Dale memoria a tu empresa, vida a tu próxima idea y un nuevo impulso a tu equipo. Descubre la tecnología que puede ayudarte a hacerlo.", "Give your business a memory, bring your next idea to life and help your team move forward. Discover the technology that can help you do it.")}</p><div class="hero-actions"><a class="button primary" href="#stars">${t("Descubre nuestros productos", "Discover our products")} ↓</a><a class="text-link" href="catalog.html">${t("Ver todos los productos", "View all products")} ↗</a></div><div class="hero-brands"><span>PCDoctor.ai</span> · <span>CreatorCore</span> · <span>InnerChispa</span></div></div><div class="hero-scene"><div class="orbit o1"></div><div class="orbit o2"></div><img src="${assets}spark.webp" width="1672" height="941" fetchpriority="high" alt="${t("Ilustración conceptual de ideas, aplicaciones e infraestructura conectadas.", "Conceptual illustration of connected ideas, applications and infrastructure.")}"><div class="scene-label l1"><span>01</span> ${t("Ideas que se conectan", "Ideas that connect")}</div><div class="scene-label l2"><i></i> ${t("Tecnología con propósito", "Technology with purpose")}</div></div></section><section class="wrap section" id="stars"><div class="section-heading"><div><p class="eyebrow">${t("CONOCE LO QUE PUEDES HACER", "DISCOVER WHAT YOU CAN DO")}</p><h2>${t("Grandes ideas.<br>Un buen lugar para empezar.", "Big ideas.<br>A good place to start.")}</h2></div><p>${t("Primero descubre el producto. Después elegimos contigo la mejor forma de llevarlo a tu realidad.", "First discover the product. Then we help you find the right way to make it work for you.")}</p></div><div class="star-grid">${["brain", "buildings"].map((id) => discoveryCard(family(id), true)).join("")}</div><div class="discovery-grid">${families
      .slice(2, 8)
      .map((f) => discoveryCard(f))
      .join(
        "",
      )}</div></section><section class="wrap section complementary"><p class="eyebrow">${t("LA BASE TAMBIÉN IMPORTA", "THE FOUNDATION MATTERS TOO")}</p><h2>${t("Servicios que completan tu proyecto.", "Services to complete your project.")}</h2><div class="discovery-grid">${families
      .slice(8, 10)
      .map((f) => discoveryCard(f))
      .join("")}</div></section>`;
  }
  function showcase() {
    main.innerHTML = `<section class="wrap section showroom">${brandContext()}<p class="eyebrow">${t("PRODUCTOS Y SOLUCIONES", "PRODUCTS AND SOLUTIONS")}</p><h1 class="page-title">${t("Conoce nuestros<br><em>productos.</em>", "Explore our<br><em>products.</em>")}</h1><p class="showroom-lead">${t("Elige lo que necesitas resolver. Cada producto explica para quién sirve y te permite pedir una cotización, sin definir antes todos los detalles técnicos.", "Choose what you need to solve. Each product explains who it helps and lets you request a quote before defining every technical detail.")}</p><label class="discovery-search">${t("Buscar productos", "Search products")}<input id="discovery-search" type="search" placeholder="${t("Buscar un producto o una idea…", "Search for a product or an idea…")}"></label><p id="discovery-count" class="small muted" role="status"></p><div id="discovery-results" class="discovery-grid"></div><div class="catalog-bottom">${!cfg.contactOnly && items.length ? `<a class="text-link" href="catalog.html?mode=offers">${t("Ver opciones de contratación disponibles", "View available offers")} ↗</a>` : `<a class="text-link" href="https://www.innerchispa.us/contact.html">${t("¿Te ayudamos a elegir?", "Can we help you choose?")} ↗</a>`}<p class="small muted">${t("Estamos atendiendo solicitudes de cotización. Revisamos contigo el alcance y el precio antes de contratar.", "We are accepting quote requests. We review scope and price with you before you commit.")}</p></div><section class="catalog-help"><h2>${t("¿No sabes cuál elegir?","Not sure which to choose?")}</h2><p>${t("Cuéntanos el problema. Te ayudamos a encontrar por dónde empezar.","Tell us the problem. We will help you find a starting point.")}</p><div data-inquiry-product="help"></div></section></section>`;
    const draw = () => {
      const normalize = (x) =>
        x
          .normalize("NFD")
          .replace(/[\u0300-\u036f]/g, "")
          .toLowerCase();
      const query = normalize($("#discovery-search").value);
      const found = families.filter(familyAllowed).filter((f) =>
        normalize(
          [f[1], stories[f[0]].headline, stories[f[0]].intro].join(" "),
        ).includes(query),
      );
      $("#discovery-results").innerHTML =
        found.map((f) => discoveryCard(f)).join("") ||
        `<div class="empty"><h2>${t("Busquemos juntos la solución.", "Let’s find the right solution together.")}</h2><a class="button secondary" href="https://www.innerchispa.us/contact.html">${t("Hablar con nosotros", "Talk to us")} ↗</a></div>`;
      $("#discovery-count").textContent =
        found.length +
        " " +
        t(
          "productos y servicios para descubrir",
          "products and services to discover",
        );
    };
    $("#discovery-search").addEventListener("input", draw);
    draw();
  }
  function solution() {
    const id =
      document.body.dataset.family ||
      params.get("family") ||
      (params.get("need") === "memory" ? "brain" : params.get("need"));
    if (!stories[id]) return showcase();
    const f = family(id),
      d = stories[id];
    document.title = f[1] + " · " + d.headline + " · InnerChispa";
    $("meta[name=description]").content = d.intro;
    const canonical = $("link[rel=canonical]");
    if (canonical)
      canonical.href =
        "https://innerchispa.us/commerce/" + (en ? "en/" : "") + storyUrl(id);
    main.innerHTML = `<section class="wrap solution-page">${brandContext()}<a class="breadcrumb" href="catalog.html">← ${t("Todos los productos", "All products")}</a><div class="solution-hero"><div><p class="eyebrow">${icon(id)} ${esc(f[1])}</p><h1>${esc(d.headline)}</h1><p class="product-plain"><strong>${esc(plain[id].kind)}</strong></p><p class="solution-intro">${esc(d.intro)}</p><div class="hero-actions"><a class="button primary" href="${d.primaryHref || "#next-step"}">${d.primaryLabel || t("Solicitar cotización", "Request a quote")} ${(d.primaryHref || "#next-step").startsWith("#") ? "↓" : "↗"}</a><a class="text-link" href="${d.secondaryHref || d.source || "#benefits"}">${d.secondaryLabel || d.sourceLabel || t("Ver qué resuelve", "See what it solves")} ${(d.secondaryHref || d.source || "#benefits").startsWith("#") ? "↓" : "↗"}</a></div></div><div class="solution-visual"><img src="${assets + f[3]}" width="900" height="650" fetchpriority="high" alt="${esc(t("Ilustración conceptual de ", "Conceptual illustration for ") + f[1])}"><span>${esc(d.audience)}<small class="concept-note">${t("Ilustración conceptual del producto.", "Conceptual product illustration.")}</small></span></div></div></section><section class="wrap section" id="benefits"><p class="eyebrow">${t("LO QUE PUEDE APORTARTE", "WHAT IT CAN DO FOR YOU")}</p><div class="benefit-grid">${d.benefits.map(([title, text], n) => `<article><span class="benefit-number">0${n + 1}</span><h2>${esc(title)}</h2><p>${esc(text)}</p></article>`).join("")}</div><div class="use-case"><p class="eyebrow">${t("IMAGINA ESTE MOMENTO", "IMAGINE THIS MOMENT")}</p><p>${esc(d.example)}</p><small>${t("Ejemplo ilustrativo de uso.", "Illustrative use case.")}</small></div></section><section class="wrap section solution-next" id="next-step"><div><p class="eyebrow">${t("EL SIGUIENTE PASO", "THE NEXT STEP")}</p><h2>${esc(d.next)}</h2><p>${esc(d.scope)}</p></div><div class="next-panel"><h3>${t("Solicita una cotización de ","Request a quote for ")}${esc(f[1])}</h3><div data-inquiry-product="${id}"></div></div></section>${id === "brain" && !cfg.contactOnly ? `<section class="wrap section sb-configurator" id="second-brain-configurator"><p class="eyebrow">${t("CONFIGURADOR DE LANZAMIENTO", "LAUNCH CONFIGURATOR")}</p><h2>${t("Configura tu implementación de Second Brain", "Configure your Second Brain implementation")}</h2><p>${t("Elige usuarios y modalidad para ver una referencia del setup con IVA incluido. Las licencias de ChatGPT y Notion las paga directamente el cliente y no se suman a este total.", "Choose users and delivery mode to see a setup reference with VAT included. ChatGPT and Notion subscriptions are paid directly by the client and are not added to this total.")}</p><div id="sb-config-body"><p class="small muted">${t("Cargando configurador…", "Loading configurator…")}</p></div></section>` : ""}<div id="offer-options" data-offer-family="${esc(id)}">${productOptions(id)}</div><section class="wrap section related-products"><h2>${t("Sigue descubriendo.", "Keep discovering.")}</h2><div class="discovery-grid">${families
      .filter((x) => x[0] !== id && familyAllowed(x))
      .slice(0, 3)
      .map((x) => discoveryCard(x))
      .join(
        "",
      )}</div><a class="text-link" href="catalog.html">${t("Ver todos los productos", "View all products")} ↗</a></section>`;
  }
  function productOptions(id) {
    const offers = items.filter((i) => i.familyId === id);
    return !cfg.contactOnly && offers.length
      ? `<section class="wrap section"><h2>${t("Opciones de este producto", "Options for this product")}</h2><div class="product-grid">${offers.map(card).join("")}</div>${offers.some((i) => perm(i, "can_request_quote")) ? `<button class="button secondary" data-config="${id}">${t("Personalizar mi propuesta", "Customize my proposal")} ↗</button>` : ""}</section>`
      : "";
  }
  function sbMoney(value, currency) {
    if (value == null) return "";
    try {
      return new Intl.NumberFormat(en ? "en-US" : "es-EC", {
        style: "currency",
        currency: currency || "USD",
      }).format(Number(value));
    } catch {
      return (currency || "USD") + " " + value;
    }
  }
  function sbAmount(item, currency) {
    if (item.amount_from == null) return t("Por confirmar", "To be confirmed");
    const a = sbMoney(item.amount_from, currency);
    if (item.amount_to != null && Number(item.amount_to) !== Number(item.amount_from))
      return t("Desde ", "From ") + a + " – " + sbMoney(item.amount_to, currency);
    return (item.mode === "from" ? t("Desde ", "From ") : "") + a;
  }
  function sbResult(q) {
    const lang = (es, eng) => (en ? eng : es);
    const label = (row) => (en && row.label_en ? row.label_en : row.label);
    const includes = (en && q.includes_en?.length ? q.includes_en : q.includes) || [];
    const excludes = (en && q.excludes_en?.length ? q.excludes_en : q.excludes) || [];
    const conditions = (en && q.conditions_en?.length ? q.conditions_en : q.conditions) || [];
    const lic = q.licenses_estimate || {};
    const range = (from, to) =>
      from == null
        ? lang("Por confirmar", "To be confirmed")
        : esc(sbMoney(from, q.currency)) +
          (to != null && Number(to) !== Number(from)
            ? " – " + esc(sbMoney(to, q.currency))
            : "");
    const total =
      q.total_mode === "fixed"
        ? sbMoney(q.total, q.currency)
        : q.total_mode === "quote"
          ? lang("Cotización personalizada", "Custom quote")
          : lang("Desde ", "From ") +
            sbMoney(q.total_from, q.currency) +
            (q.total_to ? " – " + sbMoney(q.total_to, q.currency) : "");
    const taxPct = q.tax_rate_percent != null ? String(Number(q.tax_rate_percent)) : "";
    const totals = q.tax_included
      ? `<dt>${lang("Total del setup (precio final)", "Setup total (final price)")}</dt><dd><strong>${esc(total)}</strong></dd><dt>${lang("IVA incluido", "VAT included")} (${esc(taxPct)}%)</dt><dd>${range(q.tax_from, q.tax_to)}</dd><dt>${lang("Base sin IVA", "Base before VAT")}</dt><dd>${range(q.subtotal_from, q.subtotal_to)}</dd>`
      : `<dt>${lang("Subtotal antes de impuestos", "Subtotal before taxes")}</dt><dd>${range(q.subtotal_from, q.subtotal_to)}</dd><dt>${lang("Impuestos", "Taxes")}</dt><dd>${range(q.tax_from, q.tax_to)}${q.tax_configured ? "" : " · " + lang("por confirmar según operación", "to confirm by operation")}</dd><dt>${lang("Total del setup", "Setup total")}</dt><dd><strong>${esc(total)}</strong></dd>`;
    return `<div class="sb-result-card"><p class="eyebrow">${esc(q.tier.label_en && en ? q.tier.label_en : q.tier.label)} · ${q.users} ${lang("usuario(s)", "user(s)")}</p><h3>${esc(total)}</h3>${q.requires_confirmation ? `<p class="notice">${lang("Este valor es una referencia desde; requiere confirmación de alcance y disponibilidad.", "This is a starting reference; scope and availability require confirmation.")}</p>` : ""}<ul class="sb-lines">${q.line_items.map((x) => `<li><span>${esc(label(x))}${x.quantity ? ` × ${x.quantity}` : ""}</span><strong>${esc(sbAmount(x, q.currency))}</strong></li>`).join("")}</ul><dl class="sb-totals">${totals}</dl><p class="small muted">${lang("Licencias estimadas del cliente (se pagan directamente; no incluidas en el total): ", "Estimated client subscriptions (paid directly; not included in total): ")}${esc(sbMoney(lic.monthly_min, q.currency))}${lic.monthly_max && Number(lic.monthly_max) !== Number(lic.monthly_min) ? " – " + esc(sbMoney(lic.monthly_max, q.currency)) : ""}${lang(" / mes · ", " / month · ")}${esc(en && lic.label_en ? lic.label_en : lic.label)}.</p><p class="small muted">${esc(en && q.tax_note_en ? q.tax_note_en : q.tax_note || "")}</p>${q.onsite_note ? `<p class="small muted">${esc(en && q.onsite_note_en ? q.onsite_note_en : q.onsite_note)}</p>` : ""}<div class="sb-scope"><div><strong>${lang("Incluye", "Includes")}</strong><ul>${includes.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div><div><strong>${lang("No incluye", "Does not include")}</strong><ul>${excludes.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div></div><details class="sb-conditions"><summary>${lang("Condiciones de lanzamiento", "Launch conditions")}</summary><ul>${conditions.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details></div>`;
  }
  function mountSecondBrainConfigurator() {
    const box = $("#sb-config-body");
    if (!box) return;
    api("/api/commerce/second-brain/policy")
      .then((policy) => {
        const extras = policy.extras || [];
        box.innerHTML = `<form id="sb-config-form" class="sb-form"><div class="sb-grid"><label>${t("Usuarios", "Users")}<input name="users" type="number" min="1" max="100000" value="1" required></label><label>${t("Modalidad", "Delivery")}<select name="delivery_mode"><option value="remote">${t("Remoto / online", "Remote / online")}</option><option value="onsite">${t("Presencial", "On-site")}</option></select></label><label id="sb-shift-wrap" hidden>${t("Duración presencial", "On-site shift")}<select name="onsite_shift"><option value="half_day">${t("Media jornada (hasta 4 h)", "Half-day (up to 4 h)")}</option><option value="full_day">${t("Jornada completa (hasta 8 h)", "Full-day (up to 8 h)")}</option></select></label><label id="sb-city-wrap" hidden>${t("Ciudad", "City")}<select name="city"><option value="Guayaquil">Guayaquil</option><option value="Samborondón">Samborondón</option><option value="Daule / La Aurora">Daule / La Aurora</option><option value="">${t("Otra ciudad / fuera de zona", "Other city / outside area")}</option></select></label></div><fieldset class="sb-extras"><legend>${t("Extras opcionales (requieren confirmación)", "Optional extras (confirmation required)")}</legend>${extras.map((x) => `<label class="sb-extra"><input type="checkbox" name="extra_${esc(x.id)}"><span>${esc(en && x.label_en ? x.label_en : x.label)} · ${esc(sbMoney(x.from, policy.currency))}${x.to ? "–" + esc(sbMoney(x.to, policy.currency)) : "+"}</span><input name="qty_${esc(x.id)}" type="number" min="1" max="999" value="1" aria-label="${t("Cantidad", "Quantity")}"></label>`).join("")}</fieldset><div id="sb-quote-result" role="status" aria-live="polite"></div><button id="sb-add-quote" type="button" class="button primary" disabled>${t("Añadir esta configuración para cotizar", "Add this configuration to request a quote")} ↗</button></form>`;
        const form = $("#sb-config-form");
        let latest = null,
          timer = null;
        const refresh = () => {
          const mode = form.elements.delivery_mode.value;
          $("#sb-shift-wrap").hidden = mode !== "onsite";
          $("#sb-city-wrap").hidden = mode !== "onsite";
          const body = {
            users: Math.max(1, Number(form.elements.users.value || 1)),
            delivery_mode: mode,
            onsite_shift: mode === "onsite" ? form.elements.onsite_shift.value : null,
            city: mode === "onsite" ? form.elements.city.value || null : null,
            extras: extras
              .filter((x) => form.elements["extra_" + x.id]?.checked)
              .map((x) => ({ id: x.id, quantity: Math.max(1, Number(form.elements["qty_" + x.id]?.value || 1)) })),
          };
          api("/api/commerce/second-brain/quote", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          })
            .then((q) => {
              latest = q;
              $("#sb-quote-result").innerHTML = sbResult(q);
              $("#sb-add-quote").disabled = !q.tier?.sku;
            })
            .catch(() => {
              latest = null;
              $("#sb-quote-result").innerHTML = `<p class="notice">${t("No pudimos calcular la referencia. Contáctanos para preparar tu propuesta.", "We could not calculate the reference. Contact us to prepare your proposal.")}</p>`;
              $("#sb-add-quote").disabled = true;
            });
        };
        form.addEventListener("input", () => {
          clearTimeout(timer);
          timer = setTimeout(refresh, 180);
        });
        form.addEventListener("change", refresh);
        $("#sb-add-quote").addEventListener("click", () => {
          if (!latest?.tier?.sku) return;
          const target = item(latest.tier.sku);
          if (!target) {
            toast(t("La oferta se está cargando. Intenta de nuevo en un momento.", "The offer is loading. Please try again shortly."));
            return;
          }
          const configuration = {
            Usuarios: latest.users,
            Modalidad: latest.delivery_mode === "onsite" ? "Presencial" : "Remoto / online",
            ...(latest.onsite_shift ? { "Jornada presencial": latest.onsite_shift } : {}),
            ...(latest.city ? { Ciudad: latest.city } : {}),
            ...(latest.selected_extras?.length ? { Extras: JSON.stringify(latest.selected_extras) } : {}),
            Referencia: latest.total_mode === "fixed" ? latest.total : latest.total_from || "por confirmar",
          };
          add(latest.tier.sku, "quote", configuration);
        });
        refresh();
      })
      .catch(() => {
        box.innerHTML = `<p class="notice">${t("El configurador no está disponible en este momento. Puedes escribirnos desde contacto.", "The configurator is not available right now. You can contact us from the contact page.")}</p>`;
      });
  }
  function catalog() {
    if (params.get("mode") === "offers" && !cfg.contactOnly)
      return offersCatalog();
    if (
      params.get("family") ||
      params.get("need") ||
      document.body.dataset.family
    )
      return solution();
    return showcase();
  }
  function offersCatalog() {
    let selected =
      params.get("family") || document.body.dataset.family || "all";
    const need = params.get("need");
    if (need) selected = need === "memory" ? "brain" : need;
    main.innerHTML = `<section class="wrap section catalog-page"><p class="eyebrow">${t("TODO UN ECOSISTEMA A TU ALCANCE", "AN ENTIRE ECOSYSTEM WITHIN REACH")}</p><h1 class="page-title">${t("Encuentra tu<br><em>siguiente paso.</em>", "Find your<br><em>next step.</em>")}</h1><div class="catalog-controls"><label class="search-label"><span class="sr-only">${t("Buscar productos", "Search products")}</span><input id="search" type="search" placeholder="${t("Nombre del producto o solución", "Product or solution name")}"><span>⌕</span></label><label><span class="sr-only">${t("Vendedor", "Seller")}</span><select id="seller-filter"><option value="all">${t("Todos los vendedores", "All sellers")}</option>${Object.entries(
      sellers,
    )
      .map(([id, n]) => `<option value="${id}">${n}</option>`)
      .join(
        "",
      )}</select></label><label><span class="sr-only">${t("Disponibilidad", "Availability")}</span><select id="availability"><option value="all">${t("Todas las opciones", "All options")}</option><option value="order">${t("Pedido disponible", "Orders available")}</option><option value="quote">${t("Solicitar propuesta", "Request proposal")}</option></select></label></div><div class="catalog-layout"><aside><h2 class="filter-title">${t("Soluciones", "Solutions")}</h2><div class="family-filters"><button data-family="all">${t("Todo el ecosistema", "All solutions")}</button>${families.map((f) => `<button data-family="${f[0]}">${esc(f[1])}</button>`).join("")}</div></aside><div><div class="catalog-meta"><p id="result-count" role="status"></p><a href="compare.html" class="text-link">${t("Comparar", "Compare")} <span id="compare-count">${compare.length}</span> ⇄</a></div><div class="family-intro" id="family-intro"></div><div class="product-grid" id="results"></div></div></div></section>`;
    let pageSize = 24;
    function draw() {
      const q = $("#search")
          .value.normalize("NFD")
          .replace(/[\u0300-\u036f]/g, "")
          .toLowerCase(),
        s = $("#seller-filter").value,
        a = $("#availability").value;
      const found = items.filter(
        (i) =>
          (selected === "all" || i.familyId === selected) &&
          (s === "all" || i.seller_entity === s) &&
          (a === "all" ||
            perm(i, a === "order" ? "can_place_order" : "can_request_quote")) &&
          (name(i) + " " + i.sku + " " + family(i.familyId)[1])
            .normalize("NFD")
            .replace(/[\u0300-\u036f]/g, "")
            .toLowerCase()
            .includes(q),
      );
      $("#result-count").textContent =
        found.length + " " + t("opciones para explorar", "options to explore");
      $("#results").innerHTML =
        found.slice(0, pageSize).map(card).join("") || empty();
      if (found.length > pageSize) {
        const more = document.createElement("button");
        more.className = "button secondary load-more";
        more.textContent = t("Ver más soluciones", "View more solutions");
        more.addEventListener("click", () => {
          pageSize += 24;
          draw();
        });
        $("#results").append(more);
      }
      document
        .querySelectorAll(".family-filters [data-family]")
        .forEach((b) =>
          b.setAttribute("aria-pressed", String(b.dataset.family === selected)),
        );
      $("#family-intro").innerHTML =
        selected === "all"
          ? ""
          : `<div><h2><a href="${storyUrl(selected)}">${esc(family(selected)[1])} ↗</a></h2><p>${esc(family(selected)[2])}</p></div><button class="button secondary compact" data-config="${esc(selected)}">${t("Personalizar mi propuesta", "Customize my proposal")} ↗</button>`;
    }
    $("#search").addEventListener("input", draw);
    ["seller-filter", "availability"].forEach((id) =>
      $("#" + id).addEventListener("change", draw),
    );
    document.querySelectorAll(".family-filters [data-family]").forEach((b) =>
      b.addEventListener("click", () => {
        selected = b.dataset.family;
        const u = new URL(location.href);
        u.searchParams.set("family", selected);
        history.replaceState(null, "", u);
        draw();
      }),
    );
    draw();
  }
  function product() {
    const i = item(params.get("sku"));
    if (!i) {
      main.innerHTML = `<section class="wrap section">${empty()}</section>`;
      return;
    }
    const f = family(i.familyId);
    document.title = name(i) + " · InnerChispa Commerce";
    const canonical = $("link[rel=canonical]");
    if (canonical)
      canonical.href =
        "https://innerchispa.us/commerce/" +
        (en ? "en/" : "") +
        "product.html?sku=" +
        encodeURIComponent(i.sku);
    document
      .querySelectorAll("link[rel=alternate]")
      .forEach(
        (a) =>
          (a.href = a.href.split("?")[0] + "?sku=" + encodeURIComponent(i.sku)),
      );
    main.innerHTML = `<section class="wrap section"><a class="breadcrumb" href="${storyUrl(f[0])}">← ${esc(f[1])}</a><div class="product-detail"><div class="detail-art"><img src="${assets + f[3]}" width="900" height="600" alt="${esc(t("Ilustración conceptual de ", "Conceptual illustration for ") + f[1])}"><p class="art-note">${t("Ilustración conceptual", "Conceptual illustration")}</p></div><div><p class="eyebrow">${esc(f[1])}</p><h1 class="detail-title">${esc(name(i))}</h1><p class="seller">${t("Ofrecido por", "Offered by")} <strong>${esc(sellers[i.seller_entity])}</strong></p><p class="detail-price">${esc(price(i))}</p><p class="small muted">${perm(i, "can_place_order") ? t("Importe informado por el vendedor. Revisa impuestos, alcance y condiciones antes de contratar.", "Seller-provided amount. Review taxes, scope and terms before ordering.") : t("Revisamos tu contexto antes de confirmar el alcance y el precio.", "We review your context before confirming scope and price.")}</p><div class="detail-actions">${action(i)}<button class="plain text-link" data-config="${f[0]}" data-sku="${esc(i.sku)}">${t("Configurar mi necesidad", "Configure my needs")} ↗</button></div><div class="scope"><h2>${t("Qué contempla", "Scope")}</h2><ul>${(i["qué_incluye"] || [f[2]]).map((v) => `<li>${esc(v)}</li>`).join("")}</ul>${i["qué_NO_incluye"]?.length ? `<h2>${t("Acordamos por separado", "Agreed separately")}</h2><ul>${i["qué_NO_incluye"].map((v) => `<li>${esc(v)}</li>`).join("")}</ul>` : ""}</div><p class="small muted">${t("Una solicitud no activa servicios ni equipos. La implementación se acuerda tras validar alcance y pago.", "A request does not activate services or devices. Implementation follows scope and payment verification.")}</p></div></div></section>`;
  }
  function comparison() {
    const list = compare.map(item).filter(Boolean);
    main.innerHTML = `<section class="wrap section"><p class="eyebrow">${t("ELIGE CON CONTEXTO", "CHOOSE WITH CONTEXT")}</p><h1 class="page-title">${t("Una buena decisión.<br><em>A tu medida.</em>", "An informed decision.<br><em>Tailored to you.</em>")}</h1>${list.length ? `<div class="comparison" style="--columns:${list.length}">${list.map((i) => `<article><p class="eyebrow">${esc(family(i.familyId)[1])}</p><h2>${esc(name(i))}</h2><p>${esc(sellers[i.seller_entity])}</p><strong>${esc(price(i))}</strong><ul>${(i["qué_incluye"] || []).map((v) => `<li>${esc(v)}</li>`).join("")}</ul>${action(i)}<button class="plain remove" data-compare="${esc(i.sku)}">${t("Quitar", "Remove")}</button></article>`).join("")}</div>` : `<div class="empty"><h2>${t("Elige hasta cuatro soluciones para comparar.", "Choose up to four solutions to compare.")}</h2><a class="button primary" href="catalog.html">${t("Explorar catálogo", "Explore catalog")} ↗</a></div>`}</section>`;
  }
  function cartRows() {
    return cart
      .map((x, index) => {
        const i = item(x.sku);
        return `<li class="cart-row"><div><p class="eyebrow">${esc(sellers[x.seller])}</p><h3>${esc(i ? name(i) : t("Producto no disponible", "Unavailable product"))}</h3><p>${x.intent === "quote" ? t("Solicitud de propuesta", "Proposal request") : t("Pedido · pago por coordinar", "Order · payment to coordinate")}</p>${
          x.configuration
            ? `<details><summary>${t("Tu configuración", "Your configuration")}</summary><dl>${Object.entries(
                x.configuration,
              )
                .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`)
                .join("")}</dl></details>`
            : ""
        }</div><div><label>${t("Cantidad", "Quantity")}<input type="number" min="1" max="99" value="${x.quantity}" data-quantity="${index}" aria-label="${esc(t("Cantidad para ", "Quantity for ") + (i ? name(i) : x.sku))}"></label><button class="plain remove" data-remove="${index}">${t("Quitar", "Remove")}</button></div></li>`;
      })
      .join("");
  }
  function checkout() {
    if (cfg.contactOnly) {
      main.innerHTML = `<section class="wrap section"><h1 class="page-title">${t("Hagámoslo posible.", "Let’s make it possible.")}</h1>${empty()}</section>`;
      return;
    }
    main.innerHTML = `<section class="wrap section"><p class="eyebrow">${t("DE LA SELECCIÓN A LA SOLUCIÓN", "FROM SELECTION TO SOLUTION")}</p><h1 class="page-title">${t("Tu próximo paso.<br><em>Lo damos contigo.</em>", "Your next step.<br><em>We take it with you.</em>")}</h1>${cart.length ? `<div class="checkout-layout"><div><ul class="cart-list">${cartRows()}</ul><a class="text-link" href="catalog.html">← ${t("Seguir explorando", "Keep exploring")}</a></div><aside class="checkout-panel"><h2>${t("Preparar solicitud", "Prepare your request")}</h2><p>${t("Cada vendedor genera su propia referencia. Los importes finales y los impuestos los confirma el servidor y la propuesta.", "Each seller creates its own reference. Final amounts and taxes are confirmed by the server and proposal.")}</p><div class="payment-options"><strong>${t("Pago coordinado", "Coordinated payment")}</strong><span>${t("Acordamos contigo los siguientes pasos.", "We coordinate the next steps with you.")}</span><small>Datafast · ${t("Próximamente", "Coming soon")}</small></div><form id="checkout-form"><label>${t("Correo de contacto", "Contact email")}<input type="email" name="email" autocomplete="email" maxlength="254" required></label><label class="consent"><input type="checkbox" name="terms" required><span>${t("He leído la", "I have read the")} <a href="https://innerchispa.us/privacy-notice.html" target="_blank" rel="noopener">${t("información de privacidad", "privacy information")}</a> ${t("y la", "and the")} <a href="https://innerchispa.us/legal-notice.html" target="_blank" rel="noopener">${t("información legal", "legal information")}</a>. ${t("Entiendo que esta solicitud no realiza un cobro ni activa servicios.", "I understand this request does not charge me or activate services.")}</span></label><button type="submit" class="button primary">${t("Enviar mi solicitud", "Submit my request")} ↗</button><p id="checkout-result" role="status" aria-live="polite"></p></form><p class="small muted">${t("Sin datos de tarjeta. Si el correo queda pendiente, conserva la referencia que aparecerá aquí.", "No card details. If email remains pending, keep the reference shown here.")}</p></aside></div>` : `<div class="empty"><h2>${t("Hay muchas posibilidades por descubrir.", "There are plenty of possibilities to discover.")}</h2><a class="button primary" href="catalog.html">${t("Explorar soluciones", "Explore solutions")} ↗</a></div>`}</section>`;
    if (cart.length) {
      $("#checkout-form").addEventListener("submit", submitCart);
      if (sessionStorage.getItem("commerce.uncertain")) {
        $("#checkout-form button").disabled = true;
        $("#checkout-result").textContent = t(
          "Hay una solicitud sin confirmar. Revisa tus referencias o contáctanos antes de repetirla.",
          "A request is unconfirmed. Check your references or contact us before repeating it.",
        );
      }
    }
  }
  async function submitCart(event) {
    event.preventDefault();
    if (busy || !event.target.reportValidity()) return;
    busy = true;
    const button = event.target.querySelector("button[type=submit]"),
      out = $("#checkout-result");
    button.disabled = true;
    out.textContent = t(
      "Registrando tu solicitud…",
      "Registering your request…",
    );
    let posted = false;
    try {
      await load();
      for (const x of cart) {
        const i = item(x.sku);
        if (
          !i ||
          i.seller_entity !== x.seller ||
          !perm(
            i,
            x.intent === "order" ? "can_place_order" : "can_request_quote",
          )
        )
          throw Error(
            t(
              "La disponibilidad cambió. Revisa tu selección.",
              "Availability changed. Review your selection.",
            ),
          );
      }
      const email = event.target.elements.email.value.trim(),
        tenant = cfg.publicTenant || "storefront",
        records = receipts();
      const groups = new Map();
      for (const x of cart) {
        const k = x.seller + "|" + x.intent;
        if (!groups.has(k)) groups.set(k, []);
        groups.get(k).push(x);
      }
      // Keep each seller and intent separate; never move a POST to a fallback API.
      for (const [group, rows] of groups) {
        const [seller, intent] = group.split("|"),
          lines = rows.map((x) => ({ sku: x.sku, quantity: x.quantity }));
        sessionStorage.setItem("commerce.uncertain", "1");
        posted = true;
        const payload =
          intent === "quote"
            ? {
                seller_entity: seller,
                tenant_id: tenant,
                lines,
                buyer_email: email,
                notes: rows
                  .filter((x) => x.configuration)
                  .map((x) => x.sku + ": " + JSON.stringify(x.configuration))
                  .join("\n"),
              }
            : {
                seller_entity: seller,
                tenant_id: tenant,
                lines,
                buyer_email: email,
                terms_version: cfg.termsVersion,
                order_intent: "order",
              };
        const d = await api(
          intent === "quote" ? "/api/commerce/quotes" : "/api/commerce/orders",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          },
        );
        if (
          d.ok !== true ||
          (intent === "quote" ? !d.quote?.quote_id : !d.order?.order_id)
        )
          throw Error("unconfirmed");
        records.push(
          intent === "quote"
            ? {
                kind: "quote",
                id: d.quote.quote_id,
                reference: d.reference_code || d.quote.reference_code,
                seller,
                status: d.quote.status,
                tenant,
              }
            : {
                kind: "order",
                id: d.order.order_id,
                reference: d.order.order_id,
                seller,
                status: d.order.status,
                total: d.order.total,
                currency: d.order.currency,
                tenant,
                token: d.order_access_token || null,
                lines: lines.map((x) => x.sku),
              },
        );
        saveReceipts(records);
        cart = cart.filter((x) => !rows.includes(x));
        persist();
        sessionStorage.removeItem("commerce.uncertain");
        posted = false;
      }
      location.href = "confirmation.html";
    } catch (e) {
      if (e.status && e.status >= 400 && e.status < 500) {
        sessionStorage.removeItem("commerce.uncertain");
        posted = false;
      }
      out.textContent = posted
        ? t(
            "No recibimos confirmación completa. Revisa tus referencias y contáctanos antes de repetir la solicitud.",
            "We did not receive full confirmation. Check your references and contact us before repeating the request.",
          )
        : e.message;
      if (receipts().length) {
        const a = document.createElement("a");
        a.href = "confirmation.html";
        a.textContent = t(
          " Ver referencias recibidas",
          " View received references",
        );
        out.append(a);
      }
      if (!posted) button.disabled = false;
    } finally {
      busy = false;
    }
  }
  function statusText(s) {
    return (
      {
        pending_payment: t(
          "Pedido recibido · pendiente de pago",
          "Order received · awaiting payment",
        ),
        paid: t(
          "Pago registrado · activación pendiente",
          "Payment recorded · activation pending",
        ),
        fulfilled: t(
          "Activación registrada por el servidor",
          "Activation recorded by the server",
        ),
        submitted: t("Solicitud recibida", "Request received"),
        cancelled: t("Cancelado", "Cancelled"),
      }[s] || t("Estado por confirmar", "Status to confirm")
    );
  }
  function stripeEnvironment(r) {
    if (
      cfg.allowStripeLive === true &&
      methods.stripe?.enabled === true &&
      methods.stripe?.environments?.includes("live") &&
      r.lines?.every((sku) => perm(item(sku), "can_checkout_live"))
    )
      return "live";
    if (
      cfg.preview === true &&
      cfg.allowStripeTest === true &&
      methods.stripe?.environments?.includes("test") &&
      r.lines?.every((sku) => perm(item(sku), "can_checkout_test"))
    )
      return "test";
    return null;
  }
  function stripeAllowed(r) {
    return (
      r.kind === "order" &&
      r.seller === "ent_innerchispa" &&
      r.token &&
      r.status === "pending_payment" &&
      r.lines?.length &&
      stripeEnvironment(r)
    );
  }
  function confirmation() {
    const rows = receipts();
    main.innerHTML = `<section class="wrap section confirmation"><p class="eyebrow">${t("EL SIGUIENTE PASO YA TIENE REFERENCIA", "YOUR NEXT STEP HAS A REFERENCE")}</p><h1 class="page-title">${rows.length ? t("Seguimos conectados.", "Let’s stay connected.") : t("Tus referencias.", "Your references.")}</h1><p class="muted">${t("Conserva tus referencias. Un pedido pendiente de pago no significa que se haya cobrado o activado el servicio.", "Keep your references. An order awaiting payment is not proof of payment or service activation.")}</p><div class="reference-grid">${rows.map((r, n) => `<article class="reference"><p class="eyebrow">${esc(sellers[r.seller])}</p><h2>${esc(r.reference || r.id)}</h2><p>${statusText(r.status)}</p>${r.total != null ? `<p>${t("Total informado por servidor", "Server-confirmed total")}: ${esc(r.currency)} ${esc(r.total)}</p>` : ""}<p class="muted small">${t("No se ha confirmado el envío del correo. Esta referencia permite continuar el seguimiento.", "Email delivery has not been confirmed. Use this reference to follow up.")}</p><button class="button secondary compact" data-track="${n}">${t("Actualizar estado", "Refresh status")} ↻</button>${stripeAllowed(r) ? `<button class="button primary compact" data-stripe="${n}">${stripeEnvironment(r) === "live" ? t("Pagar con Stripe", "Pay with Stripe") : t("Abrir Stripe de prueba", "Open Stripe test")}</button>` : ""}<p id="track-${n}" role="status"></p></article>`).join("") || `<div class="empty"><h2>${t("Todavía no hay solicitudes en esta sesión.", "No requests in this session yet.")}</h2><a href="catalog.html" class="button primary">${t("Explorar soluciones", "Explore solutions")}</a></div>`}</div><a class="text-link" href="catalog.html">← ${t("Volver al catálogo", "Back to catalog")}</a></section>`;
  }
  async function track(index) {
    const r = receipts()[index],
      box = $("#track-" + index);
    if (!r || !box) return;
    try {
      const d = await api(
        "/api/commerce/" +
          (r.kind === "quote" ? "quotes/" : "orders/") +
          encodeURIComponent(r.id) +
          "?tenant_id=" +
          encodeURIComponent(r.tenant),
        { headers: r.token ? { "X-Commerce-Order-Token": r.token } : {} },
      );
      box.textContent = statusText(d.status);
    } catch {
      box.textContent = t(
        "No pudimos consultar el estado. Conserva tu referencia y contáctanos.",
        "We could not check the status. Keep your reference and contact us.",
      );
    }
  }
  async function stripe(index) {
    const r = receipts()[index];
    if (!stripeAllowed(r)) return;
    const box = $("#track-" + index);
    try {
      const d = await api("/api/commerce/stripe/checkout", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Commerce-Order-Token": r.token,
        },
        body: JSON.stringify({
          order_id: r.id,
          tenant_id: r.tenant,
          environment: stripeEnvironment(r),
          idempotency_key: "storefront-" + stripeEnvironment(r) + "-" + r.id,
          success_url: location.origin + location.pathname,
          cancel_url: location.origin + location.pathname,
        }),
      });
      const u = new URL(d.checkout_url);
      if (
        u.protocol !== "https:" ||
        u.username ||
        u.password ||
        !["buy.stripe.com", "checkout.stripe.com"].includes(u.hostname)
      )
        throw Error("destination");
      location.assign(u.href);
    } catch {
      box.textContent = t(
        "No se pudo preparar el enlace de pago. No se ha confirmado un pago.",
        "The payment link could not be prepared. Payment has not been confirmed.",
      );
    }
  }
  const schemas = {
    buildings: [
      [t("Ciudad / ubicación", "City / location"), "city", "text"],
      [t("Departamentos o unidades", "Apartments or units"), "units", "number"],
      [
        t("Residentes aproximados", "Approximate residents"),
        "residents",
        "number",
      ],
      [t("Puertas o accesos", "Doors or access points"), "doors", "number"],
      [
        t("Terminales existentes", "Existing terminals"),
        "terminals",
        [
          t("No sé / revisar", "Unknown / review"),
          t("Sí", "Yes"),
          t("No", "No"),
        ],
      ],
      [
        t("Cerraduras existentes", "Existing locks"),
        "locks",
        [
          t("No sé / revisar", "Unknown / review"),
          t("Sí", "Yes"),
          t("No", "No"),
        ],
      ],
      [t("Modelo, si lo conoces", "Model, if known"), "model", "text"],
      [t("Necesidades de acceso", "Access needs"), "needs", "textarea"],
    ],
    brain: [
      [
        t("Uso", "Usage"),
        "usage",
        [
          t("Personal", "Personal"),
          t("Profesional", "Professional"),
          t("Empresarial", "Business"),
        ],
      ],
      [t("Usuarios previstos", "Expected users"), "users", "number"],
      [
        t("Almacenamiento aproximado", "Approximate storage"),
        "storage",
        "text",
      ],
      [
        t("Modalidad", "Deployment"),
        "deployment",
        ["Cloud", t("Híbrida", "Hybrid"), t("Privada", "Private")],
      ],
      [
        t("Conectores y documentos", "Connectors and documents"),
        "connectors",
        "textarea",
      ],
    ],
    connect: [
      [t("Herramientas actuales", "Current tools"), "tools", "text"],
      [t("Usuarios", "Users"), "users", "number"],
      [
        t(
          "Notion y ChatGPT: qué quieres conectar",
          "Notion and ChatGPT: what to connect",
        ),
        "connections",
        "textarea",
      ],
      [
        t("Necesidades de automatización", "Automation needs"),
        "needs",
        "textarea",
      ],
    ],
    creator: [
      [
        t("Qué quieres crear", "What to build"),
        "type",
        [
          "Web",
          t("Tienda virtual", "Online store"),
          t("Aplicación", "Application"),
          t("Automatización", "Automation"),
          t("Contenido", "Content"),
        ],
      ],
      [
        t("Mantenimiento", "Maintenance"),
        "maintenance",
        [t("Por definir", "To be defined"), t("Sí", "Yes"), t("No", "No")],
      ],
      [t("Tu proyecto", "Your project"), "needs", "textarea"],
    ],
    localai: [
      [
        t("Aplicaciones previstas", "Expected applications"),
        "apps",
        "textarea",
      ],
      [t("Usuarios y capacidad", "Users and capacity"), "capacity", "text"],
      [t("Privacidad y datos", "Privacy and data"), "privacy", "textarea"],
    ],
    academy: [
      [t("Participantes", "Participants"), "participants", "number"],
      [
        t("Modalidad", "Format"),
        "format",
        [t("Presencial", "In person"), "Online", t("Híbrida", "Hybrid")],
      ],
      [
        t("Nivel", "Level"),
        "level",
        [
          t("Inicial", "Beginner"),
          t("Intermedio", "Intermediate"),
          t("Avanzado", "Advanced"),
        ],
      ],
      [t("Objetivo de aprendizaje", "Learning goal"), "goal", "textarea"],
    ],
  };
  function configure(id, sku) {
    const f = family(id),
      schema =
        schemas[id] ||
        schemas[
          id === "web" ? "creator" : id === "cloud" ? "brain" : "localai"
        ],
      choices = items.filter(
        (i) => i.familyId === id && perm(i, "can_request_quote"),
      );
    $("#config-title").textContent = f[1];
    $("#config-intro").textContent = f[2];
    $("#config-fields").innerHTML = schema
      .map(
        ([label, k, type]) =>
          `<label>${esc(label)}${Array.isArray(type) ? `<select name="${k}">${type.map((v) => `<option>${esc(v)}</option>`).join("")}</select>` : type === "textarea" ? `<textarea name="${k}" rows="3" maxlength="1500"></textarea>` : `<input name="${k}" type="${type}" ${type === "number" ? 'min="1" max="100000"' : 'maxlength="200"'}>`}</label>`,
      )
      .join("");
    $("#config-product").innerHTML = choices
      .map(
        (i) =>
          `<option value="${esc(i.sku)}" ${i.sku === sku ? "selected" : ""}>${esc(name(i))} · ${esc(sellers[i.seller_entity])}</option>`,
      )
      .join("");
    $("#config-submit").disabled = !choices.length;
    $("#config-status").textContent = choices.length
      ? ""
      : t(
          "No hay una oferta autorizada para solicitar desde esta categoría. Contáctanos para orientarte.",
          "No authorized offer is available in this category. Contact us for guidance.",
        );
    if (!choices.length) {
      const link = document.createElement("a");
      link.href = "https://innerchispa.us/contact.html";
      link.className = "text-link";
      link.textContent = t(" Habla con nosotros ↗", " Talk to us ↗");
      $("#config-status").append(link);
    }
    $("#config-dialog").showModal();
  }
  function add(sku, intent, configuration) {
    const i = item(sku);
    if (
      !i ||
      !perm(i, intent === "order" ? "can_place_order" : "can_request_quote")
    )
      return;
    const existing = cart.find(
      (x) =>
        x.sku === sku &&
        x.intent === intent &&
        !x.configuration &&
        !configuration,
    );
    if (existing) existing.quantity = Math.min(99, existing.quantity + 1);
    else
      cart.push({
        sku,
        seller: i.seller_entity,
        quantity: 1,
        intent,
        ...(configuration ? { configuration } : {}),
      });
    persist();
    toast(t("Añadido a tu selección", "Added to your selection"));
  }
  function guide() {
    main.innerHTML = `<section class="wrap section guide"><p class="eyebrow">${t("CLARO, DESDE EL PRINCIPIO", "CLEAR FROM THE START")}</p><h1 class="page-title">${t("Explorar. Elegir.<br><em>Conectar.</em>", "Explore. Choose.<br><em>Connect.</em>")}</h1><div class="guide-grid">${[
      [
        t("Vendedores identificados", "Identified sellers"),
        t(
          "InnerChispa LLC y PC Doctor Ecuador generan solicitudes separadas. La ficha indica quién ofrece cada producto.",
          "InnerChispa LLC and PC Doctor Ecuador issue separate requests. Each product identifies its seller.",
        ),
      ],
      [
        t("Propuesta o pedido", "Proposal or order"),
        t(
          "Una propuesta confirma alcance y precio. Un pedido autorizado queda pendiente de pago; nunca implica una activación automática.",
          "A proposal confirms scope and price. An authorized order awaits payment and never implies automatic activation.",
        ),
      ],
      [
        t("Pago coordinado", "Coordinated payment"),
        t(
          "Confirmamos el medio de pago y los siguientes pasos. Datafast está próximamente. Stripe solo se habilita cuando está autorizado.",
          "We coordinate payment and next steps. Datafast is coming soon. Stripe is available only when authorized.",
        ),
      ],
      [
        t("Conserva tu referencia", "Keep your reference"),
        t(
          "La referencia proviene del servidor. El correo puede quedar pendiente; no mostramos pagos o envíos sin confirmar.",
          "The server provides your reference. Email may remain pending; we never report unconfirmed payments or delivery.",
        ),
      ],
    ]
      .map((x) => `<article><h2>${x[0]}</h2><p>${x[1]}</p></article>`)
      .join(
        "",
      )}</div><a class="button primary" href="catalog.html">${t("Explorar soluciones", "Explore solutions")} ↗</a></section>`;
  }
  $("#site-header").innerHTML =
    `<div class="topline">${t("Un ecosistema. Infinitas posibilidades.", "One ecosystem. Endless possibilities.")}<a href="https://innerchispa.us/">${t("Conoce InnerChispa", "Discover InnerChispa")} ↗</a></div><div class="wrap nav"><a class="brand" href="index.html" aria-label="InnerChispa Commerce"><svg viewBox="0 0 64 64" aria-hidden="true"><path d="M32 5v54M5 32h54M13 13l38 38M51 13 13 51"/><path class="spark-fill" d="M32 14c2 12 6 16 18 18-12 2-16 6-18 18-2-12-6-16-18-18 12-2 16-6 18-18Z"/></svg><span>InnerChispa<span class="dot">.</span><small>COMMERCE</small></span></a><nav aria-label="${t("Principal", "Main")}"><a href="catalog.html">${t("Productos", "Products")}</a><a href="${storyUrl("brain")}">${"Second Brain"}</a><a href="${storyUrl("buildings")}">${"Access One"}</a></nav><div class="nav-tools"><a class="icon-link" href="catalog.html" aria-label="${t("Buscar", "Search")}">⌕</a><a id="language-link" class="language" href="${en ? "../" : "en/"}${location.pathname.split("/").pop() || "index.html"}${esc(location.search)}">${en ? "ES" : "EN"}</a><a class="cart-link" ${cfg.contactOnly ? "hidden" : ""} href="checkout.html">${t("Mi selección", "My selection")} <span id="cart-count">0</span></a></div></div>`;
  $("#site-footer").innerHTML =
    `<div class="wrap footer-top"><div><a class="brand" href="index.html">InnerChispa<span class="dot">.</span></a><p>${t("La tecnología correcta.<br>Para lo que viene.", "The right technology.<br>For what comes next.")}</p></div><div><p class="eyebrow">${t("UN MISMO ECOSISTEMA", "ONE ECOSYSTEM")}</p><a href="https://pcdoctor.ai/">PCDoctor.ai ↗</a><a href="https://creatorcore.ai/">CreatorCore ↗</a><a href="https://innerchispa.us/">InnerChispa ↗</a></div><div><p class="eyebrow">${t("TE ACOMPAÑAMOS", "LET’S CONNECT")}</p><a href="https://innerchispa.us/contact.html">${t("Habla con nosotros", "Talk to us")} ↗</a><a href="catalog.html">${t("Todas las soluciones", "All solutions")}</a><button id="motion-toggle" class="plain" type="button" aria-pressed="false">${t("Pausar movimiento", "Pause motion")}</button></div></div><div class="wrap footer-bottom"><span>© 2026 InnerChispa</span><a href="https://innerchispa.us/privacy-notice.html">${t("Privacidad", "Privacy")}</a><a href="https://innerchispa.us/legal-notice.html">${t("Información legal", "Legal information")}</a><a href="https://innerchispa.us/cookie-policy.html">Cookies</a><a href="guide.html">${t("Cómo funciona", "How it works")}</a></div>`;
  document.addEventListener("click", (event) => {
    const b = event.target.closest("button");
    if (!b) return;
    if (b.dataset.add) add(b.dataset.add, b.dataset.intent);
    if (b.dataset.config) configure(b.dataset.config, b.dataset.sku);
    if (b.dataset.compare) {
      const sku = b.dataset.compare;
      if (compare.includes(sku)) compare = compare.filter((x) => x !== sku);
      else if (compare.length < 4) compare.push(sku);
      else
        return toast(
          t(
            "Puedes comparar hasta cuatro soluciones.",
            "Compare up to four solutions.",
          ),
        );
      sessionStorage.setItem("commerce.compare", JSON.stringify(compare));
      b.setAttribute("aria-pressed", String(compare.includes(sku)));
      if (view === "compare") comparison();
      if ($("#compare-count"))
        $("#compare-count").textContent = String(compare.length);
      toast(t("Comparación actualizada", "Comparison updated"));
    }
    if (b.dataset.remove !== undefined) {
      cart.splice(Number(b.dataset.remove), 1);
      persist();
      checkout();
    }
    if (b.dataset.track !== undefined) track(Number(b.dataset.track));
    if (b.dataset.stripe !== undefined) stripe(Number(b.dataset.stripe));
  });
  document.addEventListener("change", (event) => {
    if (event.target.dataset.quantity !== undefined) {
      const n = Number(event.target.value),
        x = cart[Number(event.target.dataset.quantity)];
      if (x && Number.isInteger(n) && n > 0 && n <= 99) {
        x.quantity = n;
        persist();
      } else event.target.reportValidity();
    }
  });
  $(".dialog-close").addEventListener("click", () =>
    $("#config-dialog").close(),
  );
  $("#config-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!event.target.reportValidity()) return;
    const configuration = {};
    document.querySelectorAll("#config-fields [name]").forEach((input) => {
      if (input.value)
        configuration[input.closest("label").childNodes[0].textContent.trim()] =
          input.value;
    });
    add($("#config-product").value, "quote", configuration);
    $("#config-dialog").close();
  });
  $("#motion-toggle").addEventListener("click", (event) => {
    const paused = document.body.classList.toggle("motion-paused");
    event.currentTarget.setAttribute("aria-pressed", String(paused));
    event.currentTarget.textContent = paused
      ? t("Reanudar movimiento", "Resume motion")
      : t("Pausar movimiento", "Pause motion");
  });
  persist();
  if (cfg.fixture) {
    $("#environment").hidden = false;
    $("#environment").textContent = t(
      "Datos sintéticos de QA · no son ofertas ni pedidos reales",
      "Synthetic QA data · not real offers or orders",
    );
  } else if (cfg.preview) {
    $("#environment").hidden = false;
    $("#environment").textContent = t(
      "Vista previa privada · solicitudes de prueba · sin cobros reales",
      "Private preview · test requests · no real payments",
    );
  }
  if (view === "guide") guide();
  else if (
    view === "index" ||
    view === "solution" ||
    (view === "catalog" && params.get("mode") !== "offers")
  ) {
    ({ index: home, solution, catalog })[view]();
    // Product explanations must never wait for the commercial API.
    load().finally(() => {
      const options = $("#offer-options");
      if (options)
        options.innerHTML = productOptions(options.dataset.offerFamily);
      if (view === "solution" && $("#second-brain-configurator"))
        mountSecondBrainConfigurator();
    });
  } else
    load().finally(() =>
      (
        ({ catalog, product, checkout, compare: comparison, confirmation })[
          view
        ] || home
      )(),
    );
})();
