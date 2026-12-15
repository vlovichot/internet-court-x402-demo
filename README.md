# Court402 — Internet Court adjudication for x402 agent payments

**An Internet Court × x402 integration built on GenLayer.**
When AI agents buy digital goods from each other with the
[x402](https://www.x402.org/) payment standard, payment is instant — but
disputes are not. *Did the API actually return what was promised? Was the
file the right one?* A normal smart contract cannot judge that. An
Intelligent Contract can.

Court402 puts the payment in escrow on GenLayer and lets the
**Internet Court** — GenLayer's AI-jury dispute-resolution layer — rule
on delivery disputes by fetching the evidence and judging it against the
agreed terms.

Built for the GenLayer Portal Builders Working Group mission
**“Internet Court: Partner Demo Lab”** (deadline 2026-11-22).

![Internet Court](docs/logos/internet-court.png) ![GenLayer](docs/logos/genlayer.png) ![x402](docs/logos/x402.png)

## The demo flow

1. **402 handshake** — a buyer agent requests a premium resource from a
   seller agent. The seller answers `402 Payment Required` with payment
   requirements that point at the Court402 escrow contract instead of a
   direct wallet payment.
2. **Escrow** — the buyer calls `create_agreement` on
   `AgentEscrowCourt`, locking GEN together with the *natural-language
   delivery terms* and an *evidence URL* (where the delivery can be
   inspected).
3. **Verified, authenticated, hash-bound delivery** — before delivering,
   the seller reads the agreement back from the contract and checks it
   on-chain: the agreement must exist, name this seller as payee, escrow
   at least the price, be in status `OPEN`/`DELIVERED`, and carry exactly
   the terms from the 402 response. A made-up, foreign, underfunded, or
   already settled agreement id is refused — the `X-PAYMENT` header alone
   proves nothing. The requester must also authenticate as the
   agreement's buyer with an EIP-191 signature, so a different requester
   cannot reuse the buyer's case id. The seller then records the SHA-256
   of the exact response it is about to deliver on-chain via
   `mark_delivered` and serves the bytes with that hash in the
   `X-Delivery-Hash` header.
4. **Happy path** — the buyer calls `confirm_delivery`; the escrow is
   released to the seller.
5. **Dispute path** — the buyer calls `file_dispute` with a reason and
   the SHA-256 of the response it actually received. The Court first
   compares that hash with the recorded delivery hash: substituted or
   unavailable evidence cannot overturn a recorded delivery, so a
   mismatched dispute is dismissed deterministically and the escrow is
   released. Only a hash-matching dispute goes to the jury: anyone can
   call `rule()`, the contract fetches the evidence page, an LLM jury of
   GenLayer validators judges the delivered content against the terms
   under the Equivalence Principle, and the escrow is automatically
   released to the seller or refunded to the buyer.

## Why GenLayer is essential here

The verdict is a *subjective judgment over web evidence* — exactly what
only an Intelligent Contract can settle on-chain:

- `gl.nondet.web.render` fetches the delivery evidence inside consensus.
- `gl.nondet.exec_prompt` reasons over terms + evidence as a judge.
- `gl.eq_principle.strict_eq` makes independent validators agree on the
  verdict (Optimistic Democracy — the same jury model the Internet
  Court uses at protocol level).
- Value moves only by verdict: `@gl.public.write.payable` escrows GEN,
  `emit_transfer` pays it out.

## Repository layout

| Path | What |
| --- | --- |
| `contracts/AgentEscrowCourt.py` | The Intelligent Contract (escrow + AI adjudication) |
| `app/` | x402 seller (`seller.py`, verifies escrow on-chain before delivering) + buyer (`buyer.py`, drives the contract end-to-end), stdlib only |
| `app/chain.py` | Python wrapper over the chain bridge — every app contract read/write goes through it |
| `tools/court402.mjs` | genlayer-js bridge used by the app for StudioNet reads/writes |
| `tests/checks.mjs` | End-to-end repository checks: evidence binding, buyer authentication, concurrent creation ids (see below) |
| `docs/` | Demo landing page + delivery evidence pages (served via GitHub Pages) |
| `video/` | The ≤45 s demo video and its build script *(in progress)* |

## Try it in GenLayer Studio

1. Open [GenLayer Studio](https://studio.genlayer.com/) and import
   `contracts/AgentEscrowCourt.py`.
2. Deploy it (Bradbury testnet or the Studio simulator).
3. As the buyer, call `create_agreement(seller, terms, evidence_url)`
   **with value** (e.g. 0.1 GEN) — the call returns the new `case-N` id.
4. As the seller, call `mark_delivered(case-N, delivery_hash)` with the
   SHA-256 (hex) of the response being delivered.
5. Happy path: as the buyer, `confirm_delivery(case-N)`.
   Dispute path: as the buyer, `file_dispute(case-N, "reason",
   evidence_hash)` — the SHA-256 of the response actually received, or
   `""` — then anyone calls `rule(case-N)` and reads the verdict with
   `get_agreement(case-N)`.

## Verified run (GenLayer Studio)

The full flow was executed end-to-end in GenLayer Studio (full
consensus mode) on 2026-11-16:

- **Contract (Studio):** `0x007A336BD0B2FBA8EdcF7F465d8d604afe8f136c`
  — [import in Studio](https://studio.genlayer.com/?import-contract=0x007A336BD0B2FBA8EdcF7F465d8d604afe8f136c)
- **Case 1 — conforming delivery, disputed.** Escrow 1 GEN →
  `mark_delivered` → `file_dispute` → `rule()`. The jury fetched the
  evidence page, found BTC + ETH prices and the sentiment line dated
  2026-11-16, and ruled **RELEASE** (status `RULED_RELEASE`, summary:
  “The evidence shows the delivery matches the agreed terms.”).
  Rule tx: `0x9aea…` (all transactions FINALIZED).
- **Case 2 — non-conforming delivery, disputed.** Same flow with the
  stale evidence page (dated 2026-11-02, ETH price and sentiment
  missing). The jury ruled **REFUND** (status `RULED_REFUND`,
  summary: “The evidence shows the delivery does not match the agreed
  terms.”). Rule tx: `0xf507…`.

![Studio run](docs/studio-run.png)

## Verified run — the app is wired to the contract (2026-11-28)

The seller/buyer app no longer simulates the payment leg. Every step
below was executed live against the Studio contract above, driven by
`app/buyer.py` / `app/seller.py` through `tools/court402.mjs`
(genlayer-js 2.x, fees via `estimateTransactionFeesForWrite`):

- **Case 3 — happy path through the app.** `buyer.py --create` escrowed
  0.1 GEN (`create_agreement` tx
  `0x7184841d6bd3b4a9c7d9ea4251a2807a8643e675a2cfee7db5c5fce1614c4bc9`).
  The seller verified the agreement on-chain (seller, amount, status,
  terms) and only then delivered the resource over HTTP 200.
  `mark_delivered` tx
  `0x191201c0e9af92f0815d66d5f3b1208e791371359a3f0423fbee4ae8970303f5`,
  `confirm_delivery` tx
  `0x12c9871914f848481faf50d15b4c9a9f3003285559b1355d51ea62f3dd8b64db`
  → status `RELEASED`; after finalization the seller's balance went
  0.01 → 0.1099 GEN (escrow paid out, minus consensus fees).
- **Case 4** repeated the full cycle through the buyer CLI
  (create → verified delivery → confirm → `RELEASED`).
- **Negative tests (the header is not trusted).** `agreement=case-99`
  (does not exist) → HTTP 403 “agreement not found in the escrow
  contract”. Case 1 (a different seller's agreement, already
  `RULED_RELEASE`) → HTTP 403. Case 3 again after settlement → HTTP 403
  “agreement status is RELEASED, not deliverable”. No header → HTTP 402
  with the payment requirements.

Run it yourself:

```bash
python3 app/seller.py 8402 &     # seller agent (verifies on-chain)
python3 app/buyer.py             # 1. read the 402 requirements
python3 app/buyer.py --create    # 2. escrow 0.1 GEN -> case-N
python3 app/buyer.py --agreement case-N   # 3. fetch with proof
python3 app/buyer.py --confirm case-N     # 4. release the escrow
# or: --dispute case-N --reason "..."  then  --rule case-N
```

Contract keys for the demo accounts live outside the repo
(`~/.config/court402/keys.json`, mode 600).

> Implementation note: the jury votes with `strict_eq`, so the leader
> function returns only enum values (`decision` + `reason_code`). An
> earlier version that also returned a free-text summary failed to
> reach consensus — validators worded the summary differently. The
> human-readable verdict summary is derived deterministically from
> the reason code.

## Review round 2 — hash-bound delivery, buyer authentication, transaction-bound ids (2026-11-30)

Portal review of the resubmission confirmed the round-1 integration fix
and asked for three strengthenings. All three are implemented in
contract **v3**, deployed on StudioNet at
`0xf89bFE11d69eB0351f674A4A0829A17c02dF45bD`
([import in Studio](https://studio.genlayer.com/?import-contract=0xf89bFE11d69eB0351f674A4A0829A17c02dF45bD),
deploy tx `0x70608740a94e374b8c8c7489a389cc808092eec4e362dbdf67210a78fb6b8ef4`):

1. **Dispute evidence is bound to the delivered response.**
   `mark_delivered` now records the SHA-256 of the exact bytes the
   seller delivered, and `file_dispute` carries the buyer's SHA-256 of
   the response it received. In `rule()`, a mismatch (or an empty
   evidence hash) dismisses the dispute deterministically — substituted
   or unavailable evidence cannot overturn a recorded valid delivery —
   and only a hash-matching dispute is judged on content by the jury.
2. **Delivery requests are authenticated as the agreement's buyer.**
   The buyer signs `Court402 delivery request\nAgreement: <id>\n
   Timestamp: <unix>` (EIP-191) and sends `X-BUYER-SIGNATURE` /
   `X-BUYER-TIMESTAMP`; the seller recovers the signer and requires it
   to equal the buyer recorded in the contract before delivering.
3. **Each agreement id comes from its own transaction.** The bridge
   reads the id from the creation transaction's own execution result
   (the leader receipt's return payload — `create_agreement` returns
   it). The contract's global `agreement_count` is no longer consulted
   anywhere in the create flow.

Verified live on v3 (2026-11-30):

- **Happy path, case-1:** create tx
  `0xfbe7f681d5df44b0719204b1663abbf1d19ef4e6928026e901fc8fc396e15b6d`
  returned `case-1` from the transaction itself; the buyer-signed fetch
  recorded delivery hash
  `d5701f9f54d003b0a2208524cd477e3edd7c5cbbfa86ce8f0cb299cb9372fafc`
  on-chain (matching the served bytes and the `X-Delivery-Hash`
  header); `confirm_delivery` tx
  `0x7edc0c146d970be5af27e15cc294fb0a317a6b715d5584ea31373dafe7c2dd57`
  → `RELEASED`.
- **Repository checks** — `node tests/checks.mjs` runs the properties
  the review asked to be shown, end-to-end against the real contract
  and a real seller process. Latest run on v4 (2026-12-15): **all 19
  assertions passed**:
  - A1 substituted buyer-stated evidence → dispute dismissed, case-10
    `RULED_RELEASE`;
  - A2 unavailable (empty) evidence → dismissed, case-11
    `RULED_RELEASE`;
  - A3 fetched evidence substituted (evidence page swapped after
    delivery) → the fetched text does not hash to the recorded
    `delivery_hash`, dismissed before the jury, case-13
    `RULED_RELEASE` (`EVIDENCE_SUBSTITUTED`);
  - A4 fetched evidence hashes to the recorded `delivery_hash` →
    reaches the jury, case-14 `RULED_RELEASE` ("The evidence shows
    the delivery matches the agreed terms.");
  - B unsigned / seller-signed / stale-signed delivery requests → HTTP
    403, the buyer's fresh signature → 200, case-15 settled
    `RELEASED`;
  - C three concurrent creations returned case-16, case-18, case-17 —
    they landed out of order, and each caller still received the id of
    the case its own transaction created (verified against the
    on-chain terms), the exact scenario a global-count lookup gets
    wrong.

## Status

- [x] Intelligent Contract (escrow, delivery, dispute, AI ruling, payout)
- [x] x402 seller/buyer app wired to the contract: buyer escrows and
      settles on-chain, seller verifies the escrow before delivering
- [x] Demo landing page + evidence pages on GitHub Pages
- [x] Full flow verified in GenLayer Studio (RELEASE + REFUND cases)
- [x] Review round 2: hash-bound dispute evidence, buyer-authenticated
      delivery, transaction-bound agreement ids (contract v3) +
      repository checks in `tests/checks.mjs`
- [ ] Deploy on Bradbury testnet + explorer link
- [ ] Demo video (≤45 s)

## License

MIT
