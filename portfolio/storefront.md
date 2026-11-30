---
project: storefront
updated: 2026-11-05
---
# Storefront
**What it is:** Example project: a small online shop (Next.js front end, Postgres, Stripe checkout).
**Repo:** you/storefront · `Projects/storefront` · desktop session "Storefront"

## Alerts
- 2026-11-05 → 2026-11-12 — The data pipeline has an uncommitted change to its nightly product export; don't rely on the new `price_band` column until it lands on main (status.py, data-pipeline)

## Now (in flight)
- Checkout redesign on branch `checkout-v2`, tests passing, waiting on review.

## Next
- Move product images to a CDN.

## Waiting on Casey (decisions, approvals, manual steps)
- Approve the new shipping-rate table before it goes live.

## Dated follow-ups
- 2026-11-20 — Renew the payment provider's webhook signing secret.

## Links to other projects
- Reads `data-pipeline`'s nightly product export (`exports/products.json`). The format is pinned by fixture tests in both repos.

## Rules other agents should know
- Prices come only from the pipeline export; never hard-code a price in the storefront.
