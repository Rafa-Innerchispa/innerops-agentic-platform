/* Minimal verified receipt; no browser-history dependency, PII or payment writes. */
(() => {
  "use strict";
  const sessionId = new URLSearchParams(location.search).get("session_id");
  if (!/^cs_(?:test_|live_)?[A-Za-z0-9]{12,240}$/.test(sessionId || "")) return;
  const en = document.body.dataset.lang === "en" || document.documentElement.lang === "en";
  const t = (es, english) => en ? english : es;
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => (
    {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]
  ));
  const money = (v, currency) => new Intl.NumberFormat(en ? "en-US" : "es-EC", {
    style: "currency", currency,
  }).format(Number(v));
  let content = "", loading = false, attempts = 0;
  const draw = () => {
    const main = document.querySelector("main");
    if (main && !main.querySelector("#stripe-order-receipt")) main.innerHTML = content;
  };
  function render(data) {
    const paid = data.payment_status === "paid";
    const stopped = ["refunded", "disputed", "cancelled"].includes(data.order_status);
    content = `<section class="wrap section confirmation" id="stripe-order-receipt">
      <p class="eyebrow">${data.sandbox ? t("PRUEBA SANDBOX · SIN DINERO REAL", "SANDBOX TEST · NO REAL MONEY") : t("RESUMEN DEL PEDIDO", "ORDER SUMMARY")}</p>
      <h1 class="page-title">${paid ? t("Pago confirmado.", "Payment confirmed.") : stopped ? t("Estado del pedido.", "Order status.") : t("Estamos verificando tu pago.", "We are verifying your payment.")}</h1>
      <p>${paid ? t("Recibimos la confirmación de Stripe. La configuración de tu servicio se coordina por separado.", "We received Stripe's confirmation. Your service setup is coordinated separately.") : stopped ? t("Este pedido requiere revisión. Contáctanos con su referencia.", "This order requires review. Contact us with its reference.") : t("No vuelvas a pagar. La confirmación puede tardar unos momentos; puedes actualizar aquí.", "Do not pay again. Confirmation can take a few moments; refresh here.")}</p>
      <article class="reference">
        <p class="eyebrow">${esc(data.seller)}</p>
        <h2>${t("Pedido", "Order")} ${esc(data.order_id)}</h2>
        <p><strong>${t("Pago", "Payment")}:</strong> ${paid ? t("Confirmado", "Confirmed") : stopped ? t("Revisar con soporte", "Contact support") : t("Pendiente de confirmación", "Awaiting confirmation")}</p>
        <ul class="cart-list">${data.lines.map(line => `<li class="cart-row"><div><h3>${esc(line.title)}</h3><p>${t("Cantidad", "Quantity")}: ${esc(line.quantity)} · ${t("Precio unitario", "Unit price")}: ${esc(money(line.unit_price, data.currency))}</p></div><strong>${esc(money(line.line_total, data.currency))}</strong></li>`).join("")}</ul>
        <p>${t("Subtotal", "Subtotal")}: ${esc(money(data.subtotal, data.currency))}</p>
        <p>${t("Impuestos registrados en el pedido", "Taxes recorded on the order")}: ${esc(money(data.tax, data.currency))}</p>
        <p class="price"><strong>${t("Total", "Total")}: ${esc(money(data.total, data.currency))}</strong></p>
        <p>${paid ? t("Siguiente paso: coordinar accesos, agenda e implementación. El pago no significa que el servicio ya haya sido configurado.", "Next step: coordinate access, schedule and implementation. Payment does not mean the service has already been configured.") : t("Conserva la referencia. No es necesario generar otro pedido.", "Keep the reference. There is no need to create another order.")}</p>
        <p class="small muted">${t("Este resumen no es una factura fiscal. El envío de correo todavía no está confirmado.", "This summary is not a tax invoice. Email delivery has not yet been confirmed.")}</p>
        <button class="button secondary" id="stripe-receipt-refresh" type="button">${t("Actualizar estado", "Refresh status")} ↻</button>
        <p class="small" id="stripe-receipt-error" role="status" aria-live="polite"></p>
      </article>
      <a class="text-link" href="catalog.html">${t("Volver al catálogo", "Back to catalog")} ↗</a>
    </section>`;
    const main = document.querySelector("main");
    if (main) main.innerHTML = content;
  }
  async function refresh() {
    if (loading) return;
    loading = true;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 12000);
    try {
      const base = String(window.INNEROS_COMMERCE?.apiBase || "").replace(/\/$/, "");
      const url = new URL(base + "/api/commerce/stripe/receipt", location.origin);
      if (url.origin !== location.origin && url.protocol !== "https:") throw Error("origin");
      const response = await fetch(url, {
        method: "POST", credentials: "omit", signal: controller.signal,
        headers: {"Content-Type":"application/json", "Accept":"application/json"},
        body: JSON.stringify({session_id: sessionId}),
      });
      const data = await response.json();
      if (!response.ok || data.ok !== true || !Array.isArray(data.lines)) throw Error("receipt");
      render(data);
      if (data.payment_status !== "paid" && !["refunded","disputed","cancelled"].includes(data.order_status) && attempts++ < 5)
        setTimeout(refresh, 2000);
    } catch {
      const box = document.querySelector("#stripe-receipt-error");
      if (box) box.textContent = t("No pudimos verificar el estado. No vuelvas a pagar; actualiza o contáctanos.", "We could not verify the status. Do not pay again; refresh or contact us.");
    } finally {
      clearTimeout(timer);
      loading = false;
    }
  }
  function start() {
    content = `<section class="wrap section" id="stripe-order-receipt"><p class="eyebrow">${t("RESUMEN DEL PEDIDO", "ORDER SUMMARY")}</p><h1>${t("Consultando tu pedido…", "Retrieving your order…")}</h1><p>${t("Verificamos el estado con el servidor. No vuelvas a pagar.", "We verify the status with the server. Do not pay again.")}</p><button class="button secondary" id="stripe-receipt-refresh" type="button">${t("Actualizar estado", "Refresh status")}</button><p id="stripe-receipt-error" role="status"></p></section>`;
    draw();
    // Legacy catalog loading may render after us. Preserve this receipt only.
    const main = document.querySelector("main");
    if (main) new MutationObserver(draw).observe(main, {childList:true});
    document.addEventListener("click", event => {
      if (event.target.closest("#stripe-receipt-refresh")) refresh();
    });
    refresh();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, {once:true});
  else start();
})();
