/* Owner panel: same-origin HttpOnly session; no secret storage or embedded keys. */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s),
    esc = (x) =>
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
  const root = "/api/commerce/admin";
  let csrf = "",
    rows = [],
    selected = null,
    ready = {};
  const messages = {
    invalid_admin_credential: "La clave no es válida.",
    catalog_login_required: "La sesión terminó. Vuelve a entrar.",
    same_origin_required: "Abre el panel en el dominio de Commerce.",
    csrf_required: "Recarga el panel antes de guardar.",
    offer_changed_reload_before_saving:
      "Otra sesión cambió este producto. Vuelve a seleccionarlo antes de guardar.",
    publish_required:
      "Activa la visibilidad para permitir cotizaciones o pedidos.",
    choose_channel_and_quote_or_order:
      "Elige al menos una web y una modalidad: cotización o pedido.",
    order_requires_price_and_scope:
      "Para aceptar pedidos debes definir precio y alcance.",
    stripe_requires_llc_order:
      "Stripe requiere un pedido vendido por InnerChispa LLC.",
    recurring_billing_not_yet_supported_use_quote:
      "El motor actual todavía no cobra suscripciones. Guarda la mensualidad como cotización, sin activar Stripe.",
    validate_stripe_test_first:
      "Habilita y valida primero el entorno de prueba de Stripe.",
    stripe_test_credentials_missing:
      "Faltan las credenciales de Stripe de prueba en el servidor.",
    stripe_live_credentials_missing:
      "Faltan las credenciales de Stripe real en el servidor.",
    read_only_backup_node:
      "Este servidor es una copia de respaldo. Administra en el servidor principal.",
  };
  const status = (s) => {
    $("#status").textContent = s;
  };
  async function api(path, body, headers = {}) {
    let r;
    try {
      r = await fetch(root + path, {
        method: body ? "POST" : "GET",
        credentials: "same-origin",
        headers: {
          ...headers,
          ...(body
            ? { "Content-Type": "application/json", "X-Commerce-CSRF": csrf }
            : {}),
        },
        ...(body ? { body: JSON.stringify(body) } : {}),
      });
    } catch {
      throw Error(
        "No se pudo confirmar la operación. Recarga el producto antes de repetirla.",
      );
    }
    const data = await r.json();
    if (!r.ok) {
      if (r.status === 401) {
        $("#workspace").hidden = true;
        $("#login-panel").hidden = false;
        csrf = "";
      }
      const detail =
        typeof data.detail === "string"
          ? data.detail
          : "Revisa los campos y el alcance de la oferta.";
      throw Error(messages[detail] || detail);
    }
    return data;
  }
  function draw() {
    const q = $("#search").value.toLowerCase(),
      state = $("#state").value;
    const found = rows.filter(
      (r) =>
        (r.offer.title + " " + r.sku).toLowerCase().includes(q) &&
        (state === "all" || r.offer.publish === (state === "published")),
    );
    $("#count").textContent = found.length + " productos";
    $("#products").innerHTML = found
      .map(
        (r) =>
          `<button data-sku="${esc(r.sku)}" aria-pressed="${r.sku === selected}"><strong>${esc(r.offer.title)}</strong><small>${esc(r.sku)} · ${r.offer.publish ? "Publicado" : "Borrador"}</small></button>`,
      )
      .join("");
  }
  const flag = (key, label, checked) =>
    `<label class="check"><input type="checkbox" name="${key}" ${checked ? "checked" : ""}><span>${label}</span></label>`;
  function edit(sku) {
    selected = sku;
    draw();
    const row = rows.find((r) => r.sku === sku),
      o = row.offer;
    $("#editor").innerHTML =
      `<p class="eyebrow">NUEVAS VENTAS DE LA TIENDA</p><h2>${esc(o.title)}</h2><p class="muted">${esc(row.sku)} · Vendedor: ${row.seller === "ent_innerchispa" ? "InnerChispa LLC" : "PC Doctor Ecuador"} · Revisión ${row.revision}</p><form id="offer-form"><label>Nombre para el cliente<input name="title" value="${esc(o.title)}" minlength="3" maxlength="180" required></label><div class="fields"><label>Precio (${esc(row.currency || "USD")})<input name="unit_price" type="number" min="0.01" step="0.01" value="${esc(o.unit_price ?? "")}" placeholder="Sin precio definido"></label><label>Modalidad<select name="billing_kind"><option value="one_time">Pago único</option><option value="monthly">Mensual</option><option value="annual">Anual</option></select></label></div><label>Qué incluye (una línea por punto)<textarea name="includes" rows="5" maxlength="10000">${esc(o.includes.join("\n"))}</textarea></label><fieldset><legend>En qué webs aparece</legend>${["innerchispa", "pcdoctor", "creatorcore"].map((k) => flag(k, { innerchispa: "InnerChispa", pcdoctor: "PCDoctor.ai", creatorcore: "CreatorCore" }[k], o.channels.includes(k))).join("")}</fieldset><fieldset><legend>Qué puede hacer el cliente</legend>${flag("publish", "Mostrar producto", o.publish)}${flag("quote", "Solicitar cotización", o.quote)}${flag("order", "Crear pedido con el precio indicado", o.order)}</fieldset><fieldset><legend>Stripe · solo InnerChispa LLC</legend>${flag("stripe_test", "Habilitar Stripe de prueba", o.stripe_test)}${flag("stripe_live", "Habilitar Stripe real", o.stripe_live)}<p class="muted">La configuración del producto es independiente de las credenciales y del permiso global de pagos. Guardar no inicia ningún cobro.</p></fieldset><p class="notice" id="billing-warning" hidden>La mensualidad o anualidad se puede preparar como cotización. El cobro recurrente aún requiere integrar suscripciones; no se cobrará como si fuera un pago único.</p><label>Motivo del cambio<input name="reason" minlength="5" maxlength="500" placeholder="Por ejemplo: precio aprobado para nuevas ventas" required></label><p id="review-change" class="notice"></p><button type="submit">Revisar cambios</button><button id="confirm-save" type="button" hidden>Confirmar y guardar</button><button id="history-button" type="button">Ver historial</button><div id="history" role="status"></div></form>`;
    const form = $("#offer-form");
    form.elements.billing_kind.value = o.billing_kind;
    let pending = null;
    const cancel = () => {
      pending = null;
      $("#confirm-save").hidden = true;
      form.querySelector("[type=submit]").hidden = false;
      $("#billing-warning").hidden =
        form.elements.billing_kind.value === "one_time";
      $("#review-change").textContent =
        "Los cambios solo afectan nuevas solicitudes de la tienda. Los pedidos y acuerdos existentes conservan sus importes.";
    };
    cancel();
    form.addEventListener("input", cancel);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      if (!form.reportValidity()) return;
      const f = form.elements;
      pending = {
        revision: row.revision,
        title: f.title.value.trim(),
        unit_price: f.unit_price.value || null,
        billing_kind: f.billing_kind.value,
        includes: f.includes.value
          .split("\n")
          .map((x) => x.trim())
          .filter(Boolean),
        channels: ["innerchispa", "pcdoctor", "creatorcore"].filter(
          (k) => f[k].checked,
        ),
        reason: f.reason.value.trim(),
        ...Object.fromEntries(
          ["publish", "quote", "order", "stripe_test", "stripe_live"].map(
            (k) => [k, f[k].checked],
          ),
        ),
      };
      $("#review-change").textContent =
        `${pending.title}: ${pending.unit_price ? pending.unit_price + " " + (row.currency || "USD") : "precio por definir"} · ${pending.billing_kind === "monthly" ? "mensual" : pending.billing_kind === "annual" ? "anual" : "pago único"}. ${pending.publish ? "Visible en " + pending.channels.join(", ") : "Sin publicar"}. Stripe real: ${pending.stripe_live ? "HABILITADO" : "apagado"}. Confirma para guardar la revisión ${row.revision + 1}.`;
      $("#confirm-save").hidden = false;
      form.querySelector("[type=submit]").hidden = true;
    });
    $("#confirm-save").onclick = async () => {
      if (!pending) return;
      $("#confirm-save").disabled = true;
      try {
        const data = await api("/catalog/" + encodeURIComponent(sku), pending);
        rows = rows.map((r) => (r.sku === sku ? data.item : r));
        edit(sku);
        status(
          "Revisión guardada en el servidor. Los contratos y pedidos existentes permanecen iguales.",
        );
      } catch (e) {
        status(e.message);
        $("#confirm-save").disabled = false;
      }
    };
    $("#history-button").onclick = async () => {
      try {
        const data = await api(
          "/catalog/" + encodeURIComponent(sku) + "/history",
        );
        $("#history").textContent =
          data.items
            .map(
              (r) =>
                `Revisión ${r.revision} · ${r.created_at}\n${r.reason}\n${r.after_json}`,
            )
            .join("\n\n") || "Aún no hay cambios guardados.";
      } catch (e) {
        status(e.message);
      }
    };
  }
  async function open() {
    ready = await api("/catalog");
    rows = ready.items;
    $("#login-panel").hidden = true;
    $("#workspace").hidden = false;
    $("#logout").hidden = false;
    $("#readiness").textContent =
      `Stripe de prueba: ${ready.stripe_test_ready ? "configurado" : "pendiente"} · Stripe real: ${ready.stripe_live_ready ? "configurado" : "pendiente"} · Permiso global de pagos: ${ready.payments_enabled ? "activo" : "apagado"}. Los acuerdos de Baires no se editan desde este panel.`;
    draw();
  }
  $("#payments-toggle").onclick = async () => {
    const enabled = !ready.payments_enabled;
    if (
      !confirm(
        enabled
          ? "¿Habilitar el permiso global de Stripe? Cada producto conserva sus propios permisos. No se realiza ningún cobro al guardar."
          : "¿Pausar nuevos pagos de esta tienda?",
      )
    )
      return;
    try {
      await api("/catalog-payments", {
        enabled,
        reason: enabled
          ? "Propietario habilita permiso global de pagos"
          : "Propietario pausa nuevos pagos",
      });
      await open();
      status("Permiso de nuevos pagos actualizado.");
    } catch (e) {
      status(
        e.message === "stripe_credentials_missing"
          ? "Primero conecta las credenciales de Stripe en el servidor."
          : e.message,
      );
    }
  };
  $("#requests-button").onclick = async () => {
    try {
      const data = await api("/requests");
      const noticeLabels = {pending:"En cola; se reintenta automáticamente",sending:"Enviando",
        sent:"Aceptado por el servidor de correo",failed:"No enviado; requiere revisión",
        blocked:"Bloqueado por configuración",uncertain:"Resultado incierto; comprobar antes de reenviar",
        not_queued:"Pendiente de preparar aviso"};
      $("#requests").hidden = false;
      $("#requests-button").textContent = "Actualizar solicitudes";
      $("#requests").innerHTML =
        "<h2>Solicitudes de la tienda</h2><p>Destino de los avisos: " +
        esc(data.owner_email || "sin configurar") +
        (data.inquiry_email_delivery === "active" ? ". Procesador de avisos en ejecución." : ". Servicio automático no disponible; las solicitudes siguen guardadas.") +
        " El estado del aviso no indica que el cliente haya recibido una respuesta.</p>" +
        (data.inquiries || []).map(r => '<article class="summary"><strong>' + esc(r.reference) + ' · ' + esc(r.product_name) + '</strong><p>' + esc(r.name) + ' · ' + esc(r.email) + '</p><p>' + esc(r.company) + ' · ' + esc(r.location) + '</p><p>Desde ' + esc(r.channel) + ' · ' + esc(r.created_at) + '</p><p><strong>Aviso por correo:</strong> ' + esc(noticeLabels[r.notice_status] || "Pendiente de comprobar") + '</p><pre style="white-space:pre-wrap">' + esc(r.needs) + '</pre><a href="mailto:' + encodeURIComponent(r.email) + '?subject=' + encodeURIComponent('Tu solicitud ' + r.reference + ' · ' + r.product_name) + '">Responder por correo ↗</a></article>').join('') +
        data.quotes
          .map(
            (r) =>
              '<article class="summary"><strong>' +
              esc(r.reference_code) +
              "</strong><p>" +
              esc(r.buyer_email) +
              " · " +
              esc(r.status) +
              '</p><pre style="white-space:pre-wrap">' +
              esc(r.notes) +
              "</pre></article>",
          )
          .join("") +
        data.orders
          .map(
            (r) =>
              '<article class="summary"><strong>' +
              esc(r.order_id) +
              "</strong><p>" +
              esc(r.buyer_email) +
              " · " +
              esc(r.total) +
              " " +
              esc(r.currency) +
              " · " +
              esc(r.status) +
              "</p></article>",
          )
          .join("") +
        ((data.inquiries || []).length || data.quotes.length || data.orders.length
          ? ""
          : "<p>Todavía no hay solicitudes de la tienda.</p>");
    } catch (e) {
      status(e.message);
    }
  };
  function sbInputs() {
    const f = $("#sb-calc-form").elements,
      out = { users: Number(f.users.value || 1) };
    for (const k of [
      "price",
      "hours",
      "labor_rate_per_hour",
      "overhead_per_project",
      "extras_cost",
      "commission_rate",
      "payment_fee_rate",
      "payment_fee_fixed",
      "target_margin",
      "onsite_cost",
      "travel_cost",
    ]) {
      if (f[k].value !== "") out[k] = f[k].value;
    }
    return out;
  }
  async function runCalculator() {
    try {
      const result = await api("/second-brain/calculator", sbInputs());
      $("#sb-calc-result").textContent = JSON.stringify(result, null, 2);
      return result;
    } catch (e) {
      $("#sb-calc-result").textContent = e.message;
      return null;
    }
  }
  $("#calculator-button").onclick = async () => {
    const section = $("#sb-calculator");
    section.hidden = false;
    await runCalculator();
  };
  $("#sb-calc-form").onsubmit = async (e) => {
    e.preventDefault();
    await runCalculator();
  };
  $("#sb-save-snapshot").onclick = async () => {
    const reason = $("#sb-calc-form").elements.reason.value.trim();
    if (reason.length < 5) {
      status("Escribe un motivo de al menos 5 caracteres para guardar el escenario.");
      return;
    }
    try {
      const data = await api("/second-brain/calculator/snapshots", {
        inputs: sbInputs(),
        reason,
      });
      $("#sb-calc-result").textContent = JSON.stringify(data.calculation, null, 2);
      status(`Escenario guardado en historial interno con ID ${data.snapshot_id}.`);
    } catch (e) {
      status(e.message);
    }
  };
  $("#sb-history-button").onclick = async () => {
    try {
      const data = await api("/second-brain/calculator/history");
      $("#sb-calc-history").textContent =
        data.items
          .map(
            (r) =>
              `#${r.id} · ${r.created_at} · ${r.actor} · ${r.reason}\n${r.result_json}`,
          )
          .join("\n\n") || "Aún no hay escenarios guardados.";
    } catch (e) {
      status(e.message);
    }
  };
  $("#login").onsubmit = async (e) => {
    e.preventDefault();
    const key = e.target.elements.key;
    try {
      const data = await api(
        "/session",
        {},
        { "X-InnerOS-Commerce-Admin": key.value },
      );
      key.value = "";
      csrf = data.csrf;
      await open();
      status("Sesión privada activa durante 30 minutos.");
    } catch (error) {
      key.value = "";
      status(error.message);
    }
  };
  $("#logout").onclick = async () => {
    try {
      await api("/session/logout", {});
      csrf = "";
      rows = [];
      $("#workspace").hidden = true;
      $("#login-panel").hidden = false;
      $("#logout").hidden = true;
      $("#editor").textContent = "";
      status("Sesión cerrada.");
    } catch (e) {
      status(e.message);
    }
  };
  $("#search").oninput = draw;
  $("#state").onchange = draw;
  $("#products").onclick = (e) => {
    const button = e.target.closest("[data-sku]");
    if (button) edit(button.dataset.sku);
  };
  (async () => {
    try {
      const data = await api("/session");
      csrf = data.csrf;
      await open();
    } catch {
      status("Introduce tu clave de administración para continuar.");
    }
  })();
})();
