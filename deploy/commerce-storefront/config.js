/** Copy to config.local.js on hosting and set your API bases (cloud first, local fallback). */
window.INNEROS_COMMERCE = {
  seller: "ent_innerchispa",
  apiBases: [
    "https://commerce.innerchispa.us",
    "https://YOUR-TAILSCALE-HOSTNAME.ts.net",
  ],
  stripeEnvironment: "test",
  termsVersion: "gov03-v0.1",
  defaultTenant: "web-storefront",
};