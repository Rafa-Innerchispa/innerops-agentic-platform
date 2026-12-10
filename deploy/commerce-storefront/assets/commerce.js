(() => {
  const cfg = window.INNEROS_COMMERCE || {};
  const bases = (cfg.apiBases || []).filter(Boolean);
  const seller = cfg.seller || "ent_innerchispa";

  async function apiFetch(path, options = {}) {
    const errors = [];
    for (const base of bases) {
      const url = base.replace(/\/$/, "") + path;
      try {
        const ctrl = new AbortController();
        const t = setTimeout(() => ctrl.abort(), 12000);
        const res = await fetch(url, { ...options, signal: ctrl.signal });
        clearTimeout(t);
        if (res.ok) return { res, base };
        errors.push(`${url} → ${res.status}`);
      } catch (e) {
        errors.push(`${url} → ${e.message || e}`);
      }
    }
    throw new Error("Commerce API no disponible. " + errors.join("; "));
  }

  async function loadCatalogStorefront() {
    const { res } = await apiFetch(
      `/api/commerce/catalog/${seller}?storefront=true`
    );
    return res.json();
  }

  async function loadHealth() {
    const { res, base } = await apiFetch("/api/commerce/health");
    const data = await res.json();
    return { ...data, activeBase: base };
  }

  function formatPrice(item) {
    if (item.price_tbd || item.unit_price == null) return "Cotizar";
    return `${item.currency || "USD"} ${item.unit_price}`;
  }

  function actionButton(item) {
    if (item.checkout_enabled) {
      return `<a class="btn btn-primary" href="checkout.html?sku=${encodeURIComponent(item.sku)}">Pagar</a>`;
    }
    return `<a class="btn btn-secondary" href="checkout.html?sku=${encodeURIComponent(item.sku)}&quote=1">Solicitar cotización</a>`;
  }

  function renderCatalogGrid(el, data) {
    const items = data.items || [];
    el.innerHTML =
      items
        .map(
          (item) => `
      <article class="card" data-sku="${item.sku}">
        <h3><a href="product.html?sku=${encodeURIComponent(item.sku)}">${item.title}</a></h3>
        <p class="meta">${item.sku}${item.family ? " · " + item.family : ""}</p>
        <p class="price">${formatPrice(item)}</p>
        <div class="actions">${actionButton(item)}</div>
      </article>`
        )
        .join("") ||
      "<p>No hay productos en catálogo para esta entidad.</p>";
  }

  async function createPaymentLink(sku, buyerEmail, quoteOnly) {
    const bodyOrder = {
      seller_entity: seller,
      tenant_id: cfg.defaultTenant || "web-storefront",
      lines: [{ sku, quantity: 1 }],
      buyer_email: buyerEmail,
      terms_version: cfg.termsVersion || "gov03-v0.1",
    };
    const { res: orderRes } = await apiFetch("/api/commerce/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(bodyOrder),
    });
    const orderJson = await orderRes.json();
    if (!orderJson.ok) throw new Error(JSON.stringify(orderJson));

    const orderId = orderJson.order.order_id;
    const idem = `web-${orderId}-${Date.now()}`;
    if (quoteOnly) {
      return {
        quote: true,
        order_id: orderId,
        message:
          "Pedido registrado. Te contactaremos con el link de pago o propuesta.",
      };
    }
    const { res: linkRes } = await apiFetch("/api/commerce/stripe/payment-link", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        order_id: orderId,
        tenant_id: cfg.defaultTenant || "web-storefront",
        environment: cfg.stripeEnvironment || "test",
        idempotency_key: idem,
        queue_notification: true,
      }),
    });
    const linkJson = await linkRes.json();
    if (!linkJson.ok) throw new Error(JSON.stringify(linkJson));
    return linkJson;
  }

  window.InnerOSCommerce = {
    loadCatalogStorefront,
    loadHealth,
    renderCatalogGrid,
    createPaymentLink,
    formatPrice,
    cfg,
  };
})();