# InnerChispa living illustration

The four ES/EN corporate and Commerce homes reuse the same new crystal-spark
illustration. It represents knowledge, AI with purpose and connected applications.
The artwork was created using the built-in image generation tool, then optimized
as a 1672×941 WebP (about 134 KB) without changing its composition. Provenance and
the prompt are in `ART-PROVENANCE.json`. This is a new concept, not a claim that
an original independently animated file was recovered.

The approach follows CreatorCore's published photographic WebGL scene: the image
is rendered with separately animated regions, not replaced by low-poly models.
Memory plates shift with different phases; the spark and AI orb rotate subtly;
the interface panes move independently; light travels between the components.
This is a shader-animated illustration, not a set of independently modeled 3D
objects. The same MIT-licensed Three.js engine already used by CreatorCore is
vendored with its license; no external CDN or paid image API is needed at runtime.

Only home pages load the module. Rendering is capped near 30 fps and DPR 1.5,
stops offscreen or in background tabs, follows the shared motion pause setting
and reduced-motion preference, and falls back to the new static image on WebGL
failure. The original asset is retained at its existing URL and in backups.

`shell.install_home_scene` and the maintained Commerce builder keep future
exports consistent. A scoped release must compare the generated files with the
last published manifest and only upload the four changed HTML homes and the five
new scene assets; never republish the older captured baseline wholesale.

## Stripe setup remains a separate gate

The connected Stripe account is `innerchispa.us`, account
`acct_1UiGzYEcRognqHZB`, in test mode. There were no configured webhook endpoints
when inspected. The connector does not provision a runtime key in Vultr.

`deploy/commerce-admin/tools/import-stripe-test.ps1` provides a masked local
Windows dialog. It accepts only restricted test keys, validates the expected
account, and saves the credential encrypted in the existing Owner Vault through
SSH stdin. It does not log the key, save a plaintext local file, activate payments,
overwrite a different stored key, modify Vultr, or touch Baires. The initial
permissions requested are account read, Checkout Sessions write and Webhook
Endpoints write. Verify permissions against real sandbox calls before going live.

After the owner supplies the key, securely configure Commerce's test key and
signed webhook on Vultr, verify isolation, and run an isolated synthetic purchase
from all three brand entry points. A Checkout redirect is not evidence of payment;
require server-side reconciliation and duplicate-event verification. The current
integration's asynchronous-event/retry behavior and SDK credential scoping must
be reviewed before this real sandbox acceptance test. This change does not claim
that end-to-end payments work. Live keys, real charges and product prices are not
enabled here. Access One monthly billing still requires subscriptions and an
approved commercial offer.
