# GPT-Register-Tool payment integration

Source: https://github.com/2951461586/GPT-Register-Tool
Pinned revision: 98b68e81c561bc7ec0b500eec3f274a4c8809935 (2026-10-19)

The sms_tool package supplies the protocol payment engine and its shared authentication, HTTP and storage dependencies. It is invoked through services.protocol_payments in an isolated subprocess. Its desktop CLI is not exposed as a web command runner.

The upstream LICENSE is retained. services/protocol-payment/LICENSE and README.md retain the original per-subtree provenance and licensing notices. Existing source headers remain intact.

Local override explicitly requested by the operator on 2026-10-19: the payment_methods.json entries for iDEAL, PIX, Kakao Pay, BLIK, TWINT and MoMo are enabled (release_tier=production, batch_enabled=true). Upstream's original catalog marks them offline. The three experimental methods keep their canary requirements. This override opens the existing adapters; it does not establish live availability. BLIK requires a fresh six-digit bank code and an explicitly submitted single-account execution.

Application credentials are read from the existing account database. The bridge supplies verified persistence and the existing mailbox readers; it does not create a second plaintext session archive. Batch parameters, adapter artifacts and reports are stored with the application's SecretBox. Runtime checkpoints contain upstream redacted history metadata.

2026-10-20 local instrumentation: `sms_tool/upi_link/context.py` and `stages.py` attach the observed Checkout session kind (`cs` / `oaics`) and selected execution rail (`cs` / `oaics` / `cpmt`) to results. The existing engine still chooses the rail from the actual Checkout response; no preliminary Checkout or fabricated eligibility is added. Registration hands saved accounts to one idempotent protocol job, with separate registration and link outcomes.
