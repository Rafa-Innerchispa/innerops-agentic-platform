// Desarrollo local — en hosting reemplazar con cloud + failover Tailscale.
(function () {
  const base = window.INNEROS_COMMERCE || {};
  window.INNEROS_COMMERCE = {
    ...base,
    apiBases: ["http://127.0.0.1:8168", ...(base.apiBases || [])],
  };
})();