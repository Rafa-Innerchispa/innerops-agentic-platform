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
  const sellers = {
    ent_innerchispa: "InnerChispa LLC",
    ent_pcdoctor: "PC Doctor Ecuador",
  };
  const families = [
    [
      "buildings",
      "Access One / Buildings",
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
      "spark.webp",
    ],
    [
      "cloud",
      "Mini Cloud",
      t("Espacio para lo que crece.", "Room for what grows next."),
      "private-ai.webp",
    ],
    [
      "creator",
      "CreatorCore",
      t("De la idea a una aplicación.", "From idea to application."),
      "applications.webp",
    ],
    [
      "web",
      "Web Factory",
      t("Una web que trabaja contigo.", "A website that works with you."),
      "applications.webp",
    ],
    [
      "localai",
      "Local AI",
      t("IA cerca de tus datos.", "AI close to your data."),
      "private-ai.webp",
    ],
    [
      "academy",
      "AI Business Academy",
      t("Aprende. Aplica. Avanza.", "Learn. Apply. Move forward."),
      "spark.webp",
    ],
    [
      "equipment",
      t("PC Doctor · Equipos y servicios", "PC Doctor · Equipment & services"),
      t("La base de tu operación.", "The foundation of your operation."),
      "ecosystem.webp",
    ],
    [
      "hosting",
      t("Hosting y servicios administrados", "Hosting & managed services"),
      t("Tu presencia, bien acompañada.", "Your presence, well supported."),
      "private-ai.webp",
    ],
  ];
  const family = (id) => families.find((f) => f[0] === id) || families[8],
    perm = (i, k) => i?.permissions?.[k] === true;
  function classify(i) {
    const s = [i.family, i.sku, i.title].join(" ");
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
    if (cfg.contactOnly && options.method && options.method !== 'GET') {
      const error = Error(t('Contacta con nosotros para preparar tu propuesta.', 'Contact us to prepare your proposal.'));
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
          "/api/commerce/catalog/" + seller + "?storefront=true",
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
  function home() {
    main.innerHTML = `<section class="hero wrap"><div class="hero-copy"><p class="eyebrow"><span class="pulse"></span> INNERCHISPA COMMERCE</p><h1>${t("Tu próxima idea.<br><em>Empieza aquí.</em>", "Your next idea.<br><em>Starts here.</em>")}</h1><p class="hero-lead">${t("Software, inteligencia artificial e infraestructura. Descubre lo que necesitas y conecta las piezas de lo que viene.", "Software, artificial intelligence and infrastructure. Find what you need and connect the pieces of what comes next.")}</p><div class="hero-actions"><a class="button primary" href="catalog.html">${t("Explorar soluciones", "Explore solutions")} ↗</a><a class="text-link" href="#possibilities">${t("Encuentra tu camino", "Find your path")} ↓</a></div><div class="hero-brands"><span>PCDoctor.ai</span> · <span>CreatorCore</span> · <span>InnerChispa</span></div></div><div class="hero-scene"><div class="orbit o1"></div><div class="orbit o2"></div><img src="${assets}spark.webp" width="1672" height="941" fetchpriority="high" alt="${t("Chispa de cristal que conecta infraestructura, aplicaciones e ideas. Ilustración conceptual.", "Crystal spark connecting infrastructure, applications and ideas. Conceptual illustration.")}"><div class="scene-label l1"><span>01</span> ${t("Ideas que se conectan", "Ideas that connect")}</div><div class="scene-label l2"><i></i> ${t("Tecnología con propósito", "Technology with purpose")}</div><p class="art-note">${t("Ilustración conceptual del ecosistema", "Conceptual ecosystem illustration")}</p></div></section><div class="ribbon"><div class="wrap"><span>SOFTWARE</span><span>AI + MEMORY</span><span>CONNECTED BUILDINGS</span><span>INFRASTRUCTURE</span><span>HUMAN KNOW-HOW</span></div></div><section class="wrap section" id="possibilities"><div class="section-heading"><div><p class="eyebrow">${t("EMPIEZA POR LO QUE QUIERES HACER", "START WITH WHAT YOU WANT TO DO")}</p><h2>${t("Encuentra tu solución.<br>Conecta lo que viene.", "Find your solution.<br>Connect what comes next.")}</h2></div><p>${t("Una solución pequeña. Un proyecto completo. Explora a tu ritmo; te ayudamos a elegir lo que encaja contigo.", "One small solution. A complete project. Explore at your pace; we will help you find the right fit.")}</p></div><div class="family-grid">${families.slice(0, 6).map(tile).join("")}</div><div class="family-minis">${families
      .slice(6)
      .map(
        (f) =>
          `<a href="catalog.html?family=${f[0]}"><strong>${f[1]}</strong><small>${f[2]}</small><b>↗</b></a>`,
      )
      .join(
        "",
      )}</div></section><section class="section catalog-feature"><div class="wrap"><div class="section-heading"><div><p class="eyebrow">${t("ELIGE TU PUNTO DE PARTIDA", "CHOOSE YOUR STARTING POINT")}</p><h2>${t("Soluciones que se adaptan<br>a lo que necesitas.", "Solutions that fit<br>what you need.")}</h2></div><a class="text-link" href="catalog.html">${t("Ver toda la selección", "View all solutions")} ↗</a></div><div class="product-grid">${featured().map(card).join("") || empty()}</div></div></section><section class="wrap section"><div class="journey"><p class="eyebrow">${t("DE EXPLORAR A HACERLO POSIBLE", "FROM EXPLORATION TO POSSIBILITY")}</p><h2>${t("Tú eliges el destino.<br>Nosotros conectamos el camino.", "You choose the destination.<br>We connect the path.")}</h2><div class="three-steps">${[
      [
        t("Explora", "Explore"),
        t(
          "Encuentra una solución o configura tu necesidad.",
          "Find a solution or configure your needs.",
        ),
      ],
      [
        t("Define", "Define"),
        t(
          "Solicita una propuesta o un pedido cuando esté disponible.",
          "Request a proposal or place an order when available.",
        ),
      ],
      [
        t("Conecta", "Connect"),
        t(
          "Acordamos alcance, pago e implementación contigo.",
          "Agree scope, payment and implementation with our team.",
        ),
      ],
    ]
      .map(
        (x, i) =>
          `<div><span>0${i + 1}</span><h3>${x[0]}</h3><p>${x[1]}</p></div>`,
      )
      .join("")}</div></div></section>`;
  }
  function catalog() {
    let selected =
      params.get("family") || document.body.dataset.family || "all";
    const need = params.get("need");
    if (need) selected = need === "memory" ? "brain" : need;
    main.innerHTML = `<section class="wrap section catalog-page"><p class="eyebrow">${t("TODO UN ECOSISTEMA A TU ALCANCE", "AN ENTIRE ECOSYSTEM WITHIN REACH")}</p><h1 class="page-title">${t("Encuentra tu<br><em>siguiente paso.</em>", "Find your<br><em>next step.</em>")}</h1><div class="catalog-controls"><label class="search-label"><span class="sr-only">${t("Buscar productos", "Search products")}</span><input id="search" type="search" placeholder="${t("¿Qué quieres hacer posible?", "What do you want to make possible?")}"><span>⌕</span></label><label><span class="sr-only">${t("Vendedor", "Seller")}</span><select id="seller-filter"><option value="all">${t("Todos los vendedores", "All sellers")}</option>${Object.entries(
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
          : `<div><h2>${esc(family(selected)[1])}</h2><p>${esc(family(selected)[2])}</p></div><button class="button secondary compact" data-config="${esc(selected)}">${t("Configura tu necesidad", "Configure your needs")} ↗</button>`;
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
    main.innerHTML = `<section class="wrap section"><a class="breadcrumb" href="catalog.html?family=${f[0]}">← ${esc(f[1])}</a><div class="product-detail"><div class="detail-art"><img src="${assets + f[3]}" width="900" height="600" alt="${esc(t("Ilustración conceptual de ", "Conceptual illustration for ") + f[1])}"><p class="art-note">${t("Ilustración conceptual", "Conceptual illustration")}</p></div><div><p class="eyebrow">${esc(f[1])}</p><h1 class="detail-title">${esc(name(i))}</h1><p class="seller">${t("Ofrecido por", "Offered by")} <strong>${esc(sellers[i.seller_entity])}</strong></p><p class="detail-price">${esc(price(i))}</p><p class="small muted">${perm(i, "can_place_order") ? t("Importe informado por el vendedor. Revisa impuestos, alcance y condiciones antes de contratar.", "Seller-provided amount. Review taxes, scope and terms before ordering.") : t("Revisamos tu contexto antes de confirmar el alcance y el precio.", "We review your context before confirming scope and price.")}</p><div class="detail-actions">${action(i)}<button class="plain text-link" data-config="${f[0]}" data-sku="${esc(i.sku)}">${t("Configurar mi necesidad", "Configure my needs")} ↗</button></div><div class="scope"><h2>${t("Qué contempla", "Scope")}</h2><ul>${(i["qué_incluye"] || [f[2]]).map((v) => `<li>${esc(v)}</li>`).join("")}</ul>${i["qué_NO_incluye"]?.length ? `<h2>${t("Acordamos por separado", "Agreed separately")}</h2><ul>${i["qué_NO_incluye"].map((v) => `<li>${esc(v)}</li>`).join("")}</ul>` : ""}</div><p class="small muted">${t("Una solicitud no activa servicios ni equipos. La implementación se acuerda tras validar alcance y pago.", "A request does not activate services or devices. Implementation follows scope and payment verification.")}</p></div></div></section>`;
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
      main.innerHTML = `<section class="wrap section"><h1 class="page-title">${t('Hagámoslo posible.', 'Let’s make it possible.')}</h1>${empty()}</section>`;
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
  function stripeAllowed(r) {
    return (
      cfg.preview === true &&
      cfg.allowStripeTest === true &&
      r.kind === "order" &&
      r.seller === "ent_innerchispa" &&
      r.token &&
      r.status === "pending_payment" &&
      r.lines?.length &&
      r.lines.every((sku) => perm(item(sku), "can_checkout_test")) &&
      methods.stripe?.environments?.includes("test")
    );
  }
  function confirmation() {
    const rows = receipts();
    main.innerHTML = `<section class="wrap section confirmation"><p class="eyebrow">${t("EL SIGUIENTE PASO YA TIENE REFERENCIA", "YOUR NEXT STEP HAS A REFERENCE")}</p><h1 class="page-title">${rows.length ? t("Seguimos conectados.", "Let’s stay connected.") : t("Tus referencias.", "Your references.")}</h1><p class="muted">${t("Conserva tus referencias. Un pedido pendiente de pago no significa que se haya cobrado o activado el servicio.", "Keep your references. An order awaiting payment is not proof of payment or service activation.")}</p><div class="reference-grid">${rows.map((r, n) => `<article class="reference"><p class="eyebrow">${esc(sellers[r.seller])}</p><h2>${esc(r.reference || r.id)}</h2><p>${statusText(r.status)}</p>${r.total != null ? `<p>${t("Total informado por servidor", "Server-confirmed total")}: ${esc(r.currency)} ${esc(r.total)}</p>` : ""}<p class="muted small">${t("No se ha confirmado el envío del correo. Esta referencia permite continuar el seguimiento.", "Email delivery has not been confirmed. Use this reference to follow up.")}</p><button class="button secondary compact" data-track="${n}">${t("Actualizar estado", "Refresh status")} ↻</button>${stripeAllowed(r) ? `<button class="button primary compact" data-stripe="${n}">${t("Abrir Stripe de prueba", "Open Stripe test")}</button>` : ""}<p id="track-${n}" role="status"></p></article>`).join("") || `<div class="empty"><h2>${t("Todavía no hay solicitudes en esta sesión.", "No requests in this session yet.")}</h2><a href="catalog.html" class="button primary">${t("Explorar soluciones", "Explore solutions")}</a></div>`}</div><a class="text-link" href="catalog.html">← ${t("Volver al catálogo", "Back to catalog")}</a></section>`;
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
      const d = await api("/api/commerce/stripe/payment-link", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Commerce-Order-Token": r.token,
        },
        body: JSON.stringify({
          order_id: r.id,
          tenant_id: r.tenant,
          environment: "test",
          idempotency_key: "storefront-test-" + r.id,
          queue_notification: false,
        }),
      });
      const u = new URL(d.payment_url);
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
        "No se pudo preparar el enlace de prueba. No se ha confirmado un pago.",
        "The test link could not be prepared. Payment has not been confirmed.",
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
    `<div class="topline">${t("Un ecosistema. Infinitas posibilidades.", "One ecosystem. Endless possibilities.")}<a href="https://innerchispa.us/">${t("Conoce InnerChispa", "Discover InnerChispa")} ↗</a></div><div class="wrap nav"><a class="brand" href="index.html" aria-label="InnerChispa Commerce"><svg viewBox="0 0 64 64" aria-hidden="true"><path d="M32 5v54M5 32h54M13 13l38 38M51 13 13 51"/><path class="spark-fill" d="M32 14c2 12 6 16 18 18-12 2-16 6-18 18-2-12-6-16-18-18 12-2 16-6 18-18Z"/></svg><span>InnerChispa<span class="dot">.</span><small>COMMERCE</small></span></a><nav aria-label="${t("Principal", "Main")}"><a href="catalog.html">${t("Explorar productos", "Explore products")}</a><a href="catalog.html?need=memory">${t("Memoria e IA", "Memory & AI")}</a><a href="catalog.html?need=buildings">${t("Edificios conectados", "Connected buildings")}</a></nav><div class="nav-tools"><a class="icon-link" href="catalog.html" aria-label="${t("Buscar", "Search")}">⌕</a><a id="language-link" class="language" href="${en ? "../" : "en/"}${location.pathname.split("/").pop() || "index.html"}${esc(location.search)}">${en ? "ES" : "EN"}</a><a class="cart-link" href="checkout.html">${t("Mi selección", "My selection")} <span id="cart-count">0</span></a></div></div>`;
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
  if (view === "index") home();
  if (view === "guide") guide();
  else
    load().finally(() =>
      (
        ({
          index: home,
          catalog,
          product,
          checkout,
          compare: comparison,
          confirmation,
        })[view] || home
      )(),
    );
})();
