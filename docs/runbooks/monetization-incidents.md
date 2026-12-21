# Monetization incident runbook

## Scope

Operate ad placements, offers, purchases, subscriptions, refunds,
chargebacks, provider outages, and purchase reconciliation.

## Kill switches

1. Kill an ad placement or offer with the authenticated kill API or
   `AdService.kill_switch` / `OfferService.kill_switch` using a required
   reason. Kills are idempotent and disable the object immediately.
2. Confirm subsequent requests return `placement_killed` or the offer
   disappears from eligibility. Killed objects never re-enable at window
   close.
3. Record actor and reason from the emitted `monetization.ad_killed.v1`
   or `monetization.offer_killed.v1` event.

## Provider outage and receipt verification

1. A failed verification leaves the purchase `pending` with audit
   `receipt_verification_failed`; no entitlement or ledger value is
   granted. Retry completion with the same provider transaction ID.
2. Provider transaction IDs are permanent idempotency keys; duplicate
   verification returns the existing receipt/entitlement. A conflicting
   reuse fails with `provider_transaction_conflict`.
3. Live Apple/Google sandbox verification requires owner-configured
   provider credentials; local flows use the fixture store verifier.

## Refund, chargeback, and debt

1. Refund/chargeback revokes the entitlement through the Phase 06
   entitlement repository and posts a compensating ledger transaction;
   ledger history is never edited.
2. If the granted value was already spent, compensation fails closed and
   an open debt record is created for support review. Do not force a
   negative player balance.
3. Support views require a `support_case_id` and actor; every access is
   audited as `support_access`.

## Subscription expiry and renewal

1. `expire_entitlements` expires due subscriptions and emits
   `monetization.subscription_expired.v1` once per entitlement.
2. Renewals use a new `renewal_transaction_id` and extend the existing
   entitlement; duplicate renewal IDs are idempotent and conflicting
   reuse returns `renewal_transaction_conflict`.

## Reconciliation

Run `POST .../monetization/purchases/reconcile` or
`PurchaseService.reconcile()`. Any finding (`purchase_without_entitlement`,
`entitlement_without_purchase`, `ledger_transaction_missing`,
`refund_without_compensation`, duplicate provider transaction) is a
Sev-1 integrity issue: preserve records, open a support case, and create
review-only repair proposals rather than editing value directly.
