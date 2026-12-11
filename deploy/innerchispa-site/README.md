# InnerChispa public website coherence

This is a scoped repair of the currently published website, captured via SFTP
on 11 December 2026. It does not rebuild production from a previous main branch
or from the unrelated Astro Living Portfolio (which serves the Lab).

`source/` retains the exact public baseline: corporate/product/legal/Commerce HTML,
selected original styles, and the original Commerce runtime. Its manifest and
`.gitattributes` preserve bytes across Windows/Linux. No PHP, credentials, customer
database, SMTP/Stripe settings, Baires application or server configuration is
included or modified.

## One navigation and visual identity

`shell.py` owns ES/EN navigation: Products with the eight current families and
two complementary service categories, Ecosystem, Projects, About, Partnerships,
Contact, and a visible Store button. It preserves the existing logo artwork.
`shell.css` applies violet, blue and amber to existing page layouts and restores
gentle motion to the logo, illustration and decorative UI line. Original Second
Brain/InnerOS animations remain intact. Motion can be paused across the site,
and reduced-motion preferences are honored. Consent/policy styling is harmonized
without changing tracking defaults, text, form controls or submission behavior.

The existing hero illustration is a 1672×941 single-frame WebP. No original
independently animated star/accessory artwork was found. The new movement is a
CSS presentation of that same approved image, not a recovered original animation
or newly generated artwork.

## Content hierarchy

Home now explains what the business helps with, highlights Second Brain and
Access One, offers direct access to the other six products, states three next
steps, and keeps founder evidence and contact. It reduces the visible main text
from roughly 870 to 334 words. Detailed brand/technology/prototype content remains
on the existing Ecosystem, Projects, About and technical pages.

The old Products/Solutions URLs resolve to the current commercial catalog.
The old English-only founder/deck duplicates resolve to their maintained pages.
The original files remain in the captured baseline and deployment backups.
Projects is explicitly presented as development/research rather than a list of
ready-to-buy products. No pricing, availability or performance claims are added.

Commerce explanations render immediately; commercial API availability only
updates authorized offer controls. Reading about a product no longer waits for
catalog requests. `deploy/commerce-storefront/build.py` includes this common
shell in future exports, avoiding another separate storefront menu.

## Build and release

```
python deploy/commerce-storefront/build.py
python deploy/innerchispa-site/build.py --output <candidate>
python deploy/innerchispa-site/verify_content.py <candidate>
```

The release manifest selects 107 publication files: 102 HTML pages, four shared
assets, and the updated Commerce runtime. Other copied files are preview-only.
Only manifest paths may be uploaded under `public_html/innerchispa.us/`.
Existing files must match their captured hashes immediately before publication;
new paths must not overwrite unknown files. Back up all touched paths, verify
readback hashes and public journeys, and restore only this scope on failure.
Never upload the entire repository, replace API directories, or use delete sync.

The content contract checks all original forms, main content except deliberately
edited pages, and homepage verification metadata. Browser QA separately checks
all pages at 320/390/768/1440, menus, aliases, actual animation progression,
pause/reduced-motion, and existing Commerce flows with synthetic fixtures.
