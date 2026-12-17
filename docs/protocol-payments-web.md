# Protocol payments in BAI Console

Open **支付中心 → 协议提链**. The original direct-card workbench remains under 操作台.

The payment engine is vendored from GPT-Register-Tool revision `98b68e81c561bc7ec0b500eec3f274a4c8809935`. See `vendor/gpt_register_tool/PROVENANCE.md` and the retained licenses. The operator explicitly requested enabling iDEAL, PIX, Kakao Pay, BLIK, TWINT and MoMo despite the upstream catalog's offline flags. All 15 adapters are exposed; QRIS, Bizum and Naver Pay keep explicit Canary execution. Integration and fixture results do not establish real provider availability.

1. Import existing ChatGPT credentials in 账号管理. Execution reads the current account row at the JIT gate, never a historical copied AT.
2. Choose the payment method and select Checkout and Approve proxy pools independently. Each pool can combine saved proxy IDs with manually supplied addresses. Exit-country and billing-country fields are independent. The existing engine validates and rewrites supported sticky country/session proxy syntax and checks exit-country evidence. Changing a country selector does not relocate an ordinary fixed proxy.
3. Save the pools explicitly if desired. Parameters are encrypted with the existing credential key under `/runtime/protocol-payments/jobs.db`.
4. Start with a small Canary. 资格探测 creates Checkout and reads availability/offer evidence; it stops before payment-method creation/Confirm. Setting the sample size to 0 executes the selected cohort, except experimental methods require a positive Canary.
5. Review AT 200, eligibility, method visibility, explicitly observed Approve success, URL artifacts and QR artifacts separately. Missing evidence stays unknown. A ready link/QR is not a claim that wallet payment settled.

BLIK requires a fresh six-digit bank code. It submits a single-account payment confirmation, rather than extracting a reusable link. It does not automatically retry or resume a saved code. Check the bank's displayed amount when confirming.

## Execution and recovery

- A separate subprocess owns each batch; at most one batch per method is active. Account leases prevent another method from using the same selected accounts concurrently. Workers respect the configured method concurrency cap.
- The original JIT/recovery engine probes the AT, then attempts RT → session Cookie → protocol email OTP → Codex OAuth after a 401. RT/Cookie candidates are persisted only after the engine's HTTP 200 verification. The existing Outlook/iCloud/configured-mail readers supply OTP; unrelated mailboxes are never claimed. The headless deployment does not launch a browser recovery fallback.
- Existing-account lookup and verified writes are bridged to the application's account database. Replacement credentials do not create a second plaintext session JSON archive. Raw HTTP/browser output is not exposed through the web API.
- Upstream operation journals, method Canary state and atomic checkpoint files live under `/runtime/protocol-payments/engine/<method>`. Logs/checkpoints contain redacted history metadata. Actual URL/QR artifacts and task specifications are stored encrypted.
- Stop means: finish the currently executing remote operation and block additional account starts. No forced cancellation or automatic replay is attempted while a provider request may have reached the server.
- Resume is explicit and keeps the original request/configuration signature and idempotency identifiers. Completed/nonretryable rows are retained; unknown outcomes block resume. A service/process interruption preserves account leases for review.
- For unknown/interrupted tasks, first reconcile the official bill/provider/subscription records, then use 记录人工对账. This records the administrator's evidence and unlocks the account lease; it does not contact the provider or automatically retry. Original unknown rows remain in the historical report. A new request is an explicit separate action.

## API

All routes inherit the existing administrator authentication boundary:

- `GET /api/payments/protocol/methods`
- `GET|PUT /api/payments/protocol/profile`
- `GET|POST /api/payments/protocol/jobs`
- `GET /api/payments/protocol/jobs/{id}`
- `GET /api/payments/protocol/jobs/{id}/events?after=0`
- `POST /api/payments/protocol/jobs/{id}/stop`
- `POST /api/payments/protocol/jobs/{id}/resume`
- `POST /api/payments/protocol/jobs/{id}/reconciliation`

Task lists return small summaries without proxy credentials or full QR images. Detailed reports are fetched when opened, and polling stops after the task ends. Payment terminal results preserve `completed`, `failed`, `cancelled`, `unknown`, `timed_out`, `retryable`, `error_stage` and reconciliation flags.

## UPI link monitoring

Generated UPI instructions URLs register encrypted durable watchers automatically. Existing saved UPI artifacts are scanned once on service startup. Only HTTPS `payments.stripe.com/upi/instructions/…` pages are fetched, through the payment's proxy; account AT/Cookies are never sent to the instructions page. Transport failures can try one alternate saved Checkout proxy. There is no direct server-exit fallback. Redirects are validated, and responses have size/time bounds.

The server has two bounded probe workers. It checks new links every 30 seconds for five minutes, then every five minutes, for up to 24 hours. Authorized/failed/cancelled/expired pages stop automatic polling; manual checks remain available. The watcher survives browser closure and service restarts. A transient failure preserves previous provider evidence and exposes a separate last-check error. A verified `succeeded` state means **customer authorized**, and never implies Plus activation or automatic reconciliation of unknown payments.

The UI displays an instructions-page countdown only when Stripe actually supplied `expires_at`. It uses server time and ticks locally once a second. An already authorized page is never shown as expired; an overdue local timer says that expiry is awaiting verification until the provider page confirms it.

Use **查订阅** for a separate read-only official accounts check. A 401 produces **subscription unknown / token invalid**, never Plus or Free. No OTP or credential refresh is performed by this button. The original upi-checkout `at_check.py` 401-to-Plus bug is fixed in `docs/patches/upi-checkout-subscription-evidence.patch`; that standalone project is not deployed as a second site.

Monitoring APIs inherit administrator authentication:

- `GET /api/payments/protocol/links?job_id=…` (latest 100 globally, up to 1000 for one task)
- `POST /api/payments/protocol/jobs/{id}/links/{account_ref}/refresh`
- `POST /api/payments/protocol/jobs/{id}/links/{account_ref}/subscription`

`APP_ENABLE_UPI_MONITOR=0` disables background network checks for isolated previews/tests. Production enables them by default. Monitoring never creates Checkout, confirms a payment, changes a task's terminal result or releases a payment account lease.
# One-click registration and automatic UPI extraction (2026-10-20)

Both registration forms offer `注册后自动提链` (enabled initially for ChatGPT). The request field is `auto_extract_link`; API clients that omit it retain registration-only behavior. Save Checkout and Approve pools on the protocol payment page first. The backend validates and snapshots those pools before scheduling registration or claiming a mailbox. A busy UPI method is rejected at this point.

After the registration batch finishes, only saved successful account IDs are handed to one UPI extraction job (serial, no automatic retry). Its `source_task_id` has a unique database index: repeated handoff cannot create another job, including after unknown results or restart. Stop before handoff skips extraction; stop during extraction is forwarded to the existing payment job. A later payment failure leaves the registered accounts and registration counters intact. If another operation occupies the method while registration runs, the link stage reports the conflict without re-registering.

The actual Checkout response selects CS or OAICS by session ID prefix. An advertised UPI custom payment method selects CPMT. The engine reuses that Checkout for execution; there is no separate mode-detection Checkout. Results and encrypted artifacts preserve `checkout_mode` and `execution_mode`. Unknown prefixes fail explicitly. Official eligibility and provider outcomes remain authoritative; a link is not evidence of an active subscription.

Task metadata and SSE expose a small `auto_link` summary and job ID without proxy credentials. The shared task panel shows modes, per-account links, link monitoring and expiry countdown. Successful HTTPS links also appear in the account list. After restart, interrupted jobs require review rather than automatic Checkout replay.

