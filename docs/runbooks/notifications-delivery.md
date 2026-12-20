# Notification delivery response

## Scope

The notification service renders versioned templates and delivers them
through the in-game inbox, Resend email, Amazon SNS mobile push
(APNs/FCM), and VAPID web push. Preferences, consent, quiet hours, and
frequency caps gate every send; provider failures retry with bounded
backoff and dead-letter; invalid tokens retire.

Owner: platform_operations_owner. Dashboard: `notifications`.
Alerts: `NotificationDeadLetterSurge` (more than 25 dead letters in 15
minutes).

## Channel and provider matrix

| Channel | Provider | Failure classes |
|---|---|---|
| inbox | internal | never transient; delivers synchronously |
| email | Resend | transient (API 5xx) → retry; permanent (reject) → dead letter |
| push | Amazon SNS (APNs/FCM) | transient (throttle) → retry; invalid token → retire + dead letter |
| web_push | VAPID | invalid subscription (410) → retire + dead letter |

## Diagnosis

1. Read the send ledger: per-channel attempts with status
    (`delivered`, `failed`, `dead_letter`), reasons, and provider
    receipts.
2. Read the audit trail: every send, suppression (opt-out, cap),
    deferral (schedule, quiet hours), delivery, dead-letter, token
    retirement, and reward claim is recorded.
3. Classify by the reason codes:
    - `resend_unavailable` / `sns_throttled`: provider incident.
    - `token_invalid` / `subscription_expired`: recipient state, not an
      incident; tokens retired automatically.
    - `marketing_consent_required`: correct behavior; never override.
    - `recipient_token_missing`: the player has no active token for the
      channel.

## Response

### Provider outage

1. Retries run inside the dispatch task with bounded exponential
   backoff (10 s doubling to 1 hour, six retries). No manual retries.
2. Sends never switch channels unless the send command declared
   `failover`; a `strict` send dead-letters on its channel.
3. Dead-lettered sends stay queryable with their reason; re-send only
   after the provider recovers, with a new idempotency key or the same
   key (dedupe replays the stored outcome).

### Invalid tokens

1. A provider-reported invalid token retires immediately; the player's
   other tokens and channels stay active. Retired tokens never receive
   further sends.
2. Device token rotation registers the new token and retires the old
   with reason `rotated`.
3. Account deletion retires every token for the player; the sweep task
   verifies the cleanup.

### Consent, quiet hours, and caps

1. Marketing sends require recorded consent (`marketing_consent`),
   otherwise the API rejects the send. Never grant consent on a
   player's behalf.
2. Critical security and purchase notifications ignore the marketing
   opt-out (recorded in the audit) but still obey quiet hours for
   non-critical channels and provider-level legal rules.
3. Quiet hours defer the send; the scheduled retry delivers after the
   window. Frequency caps suppress per channel per player and record
   `send_suppressed` in the audit.

### Inbox reward claims

1. An inbox message references a reward action ID; the claim calls the
   separate idempotent reward action. Claiming twice is a no-op with
   the same receipt — economy value is never granted twice.
2. A missing reward action reference is an invalid message: reject and
   audit; never attach economy value to the notification itself.

## Recovery criteria

- Dead-letter rate returns to zero for the affected channel.
- No active tokens remain retired as invalid without a device rotation.
- Audit shows delivered receipts for retried sends.

## Post-incident

Record the channel, provider, duration, and dead-letter count. If a
provider returned invalid-token for healthy devices, file a provider
defect and re-register affected devices through rotation.
