#!/usr/bin/env python3
"""
Court402 demo seller - a minimal x402-style paid API with escrow checks
and buyer-authenticated, hash-bound delivery.

The seller agent offers a premium market report. Instead of asking for a
direct wallet payment, its 402 response points the buyer at the Court402
escrow contract on GenLayer StudioNet: the buyer locks GEN in the
contract with delivery terms + an evidence URL, then re-requests the
resource with an X-PAYMENT proof header carrying the agreement id.

The seller does NOT take the header on faith:

1. It reads the agreement back from the contract (app/chain.py ->
   tools/court402.mjs) and delivers only if the on-chain record proves
   all of: the agreement exists, it names THIS seller as the payee, the
   escrowed amount covers the price (0.1 GEN), its status is OPEN or
   DELIVERED, and the locked terms are exactly the offered terms.
2. It authenticates the requester as the agreement's buyer: the request
   must carry an EIP-191 signature (X-BUYER-SIGNATURE over
   "Court402 delivery request\\nAgreement: <id>\\nTimestamp: <unix>",
   with X-BUYER-TIMESTAMP for freshness) whose recovered address equals
   the buyer recorded in the contract. A different requester cannot
   reuse the buyer's case id.
3. Delivery is bound to the delivered bytes: before serving, the seller
   records the SHA-256 of the exact response body on-chain via
   mark_delivered (or, if already recorded, checks the record matches),
   and returns the hash in the X-Delivery-Hash response header. A later
   dispute must present evidence with this hash or it cannot overturn
   the delivery.

Anything else - an unknown id, someone else's agreement, a bad or stale
signature, an underfunded or already-settled case - is refused with
403, and if the chain cannot be read the seller fails closed with 503
instead of delivering.

Run:  python3 app/seller.py [port]        (default 8402)
Then: python3 app/buyer.py                (walks the handshake)

Python standard library only; chain access shells out to the Node
bridge in tools/ (genlayer-js).
"""

import hashlib
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chain  # noqa: E402

ESCROW_CONTRACT = chain.ESCROW_CONTRACT
SELLER_ADDRESS = chain.SELLER_ADDRESS
PRICE_WEI = 100_000_000_000_000_000  # 0.1 GEN
AUTH_MAX_SKEW_SECONDS = 300

TERMS = (
    "The premium report must contain: the BTC price, the ETH price, and a "
    "one-line market sentiment, all dated 2026-11-16."
)

EVIDENCE_URL = (
    "https://vlovichot.github.io/internet-court-x402-demo"
    "/evidence/good-delivery.txt"
)

RESOURCE = {
    "report": "Court402 premium market snapshot",
    "date": "2026-11-16",
    "BTC": "$97,240",
    "ETH": "$3,412",
    "sentiment": "Cautiously bullish - ETF inflows positive for a 6th day.",
}

# The exact bytes the seller delivers; their SHA-256 is the delivery hash
# recorded on-chain and returned in the X-Delivery-Hash header. Lines are
# flush-left on purpose: the Court fetches the evidence URL with a text
# renderer that strips leading whitespace, so the delivered bytes are
# shaped to survive that fetch verbatim and hash to the recorded
# delivery_hash (see contracts/AgentEscrowCourt.py, fetched-evidence gate).
RESOURCE_BODY = "\n".join(
    line.lstrip() for line in json.dumps(RESOURCE, indent=2).splitlines()
).encode()
DELIVERY_HASH = hashlib.sha256(RESOURCE_BODY).hexdigest()


def payment_requirements() -> dict:
    return {
        "x402Version": 1,
        "error": "Payment required",
        "accepts": [
            {
                "scheme": "escrow",
                "network": "genlayer-studionet",
                "asset": "GEN",
                "amount": "0.1",
                "payTo": "Court402 escrow contract",
                "escrowContract": ESCROW_CONTRACT,
                "seller": SELLER_ADDRESS,
                "terms": TERMS,
                "evidenceUrl": EVIDENCE_URL,
                "instructions": (
                    "Call create_agreement(seller, terms, evidenceUrl) on "
                    "the escrow contract with 0.1 GEN, then retry this "
                    "request with header 'X-PAYMENT: agreement=<case-id>' "
                    "plus an EIP-191 buyer signature: sign "
                    "'Court402 delivery request\\nAgreement: <case-id>\\n"
                    "Timestamp: <unix seconds>' with the buyer key and send "
                    "X-BUYER-SIGNATURE / X-BUYER-TIMESTAMP. The seller "
                    "verifies the agreement and the signature on-chain "
                    "before delivering, and records the delivered "
                    "response's SHA-256 in the contract."
                ),
            }
        ],
    }


def auth_message(agreement_id: str, timestamp: str) -> str:
    return f"Court402 delivery request\nAgreement: {agreement_id}\nTimestamp: {timestamp}"


def read_agreement(agreement_id: str) -> tuple[dict | None, str | None]:
    """Read an agreement from the contract.

    Returns (agreement, None), or (None, 'notfound' | 'chain:<detail>').
    """
    try:
        return chain.get_agreement(agreement_id), None
    except chain.ChainError as e:
        if "execution failed" in str(e):
            # The contract reverts on unknown ids: no such agreement.
            return None, "notfound"
        return None, f"chain:{e}"


def authenticate(agreement_id: str, agreement: dict, headers) -> tuple[bool, str]:
    """Prove the requester is the agreement's buyer, by EIP-191 signature."""
    signature = headers.get("X-BUYER-SIGNATURE", "")
    timestamp = headers.get("X-BUYER-TIMESTAMP", "")
    if not signature or not timestamp:
        return False, "delivery requests must be authenticated as the buyer (missing signature headers)"
    try:
        ts = int(timestamp)
    except ValueError:
        return False, "invalid X-BUYER-TIMESTAMP"
    if abs(int(time.time()) - ts) > AUTH_MAX_SKEW_SECONDS:
        return False, "buyer signature timestamp is stale"
    claimed = headers.get("X-BUYER-ADDRESS", "")
    if claimed and claimed.lower() != agreement.get("buyer", "").lower():
        return False, "claimed buyer address does not match the agreement"
    try:
        recovered = chain.recover_address(auth_message(agreement_id, timestamp), signature)
    except chain.ChainError as e:
        return False, f"buyer signature unverifiable: {e}"
    if recovered.lower() != agreement.get("buyer", "").lower():
        return False, "requester is not the agreement's buyer"
    return True, "buyer authenticated"


def check_terms(agreement: dict) -> tuple[bool, str]:
    """The on-chain payment checks: seller, amount, status, terms."""
    if agreement.get("seller", "").lower() != SELLER_ADDRESS.lower():
        return False, "agreement names a different seller"
    try:
        amount = int(agreement.get("amount", 0))
    except (TypeError, ValueError):
        return False, "agreement amount unreadable"
    if amount < PRICE_WEI:
        return False, f"escrowed amount {amount} wei is below the 0.1 GEN price"
    if agreement.get("status") not in ("OPEN", "DELIVERED"):
        return False, f"agreement status is {agreement.get('status')}, not deliverable"
    if agreement.get("terms") != TERMS:
        return False, "agreement terms do not match the offered terms"
    return True, "verified on-chain"


def record_delivery(agreement_id: str, agreement: dict) -> tuple[bool, str]:
    """Bind this delivery to its bytes on-chain (idempotent).

    OPEN: the seller marks delivery with the response's SHA-256.
    DELIVERED: the recorded hash must equal this response's hash.
    """
    status = agreement.get("status")
    if status == "DELIVERED":
        if agreement.get("delivery_hash") != DELIVERY_HASH:
            return False, "recorded delivery hash does not match this response"
        return True, "delivery already recorded"
    try:
        chain.mark_delivered(agreement_id, DELIVERY_HASH)
    except chain.ChainError as e:
        return False, f"delivery could not be recorded on-chain: {e}"
    return True, "delivery recorded on-chain"


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _refuse(self, code: int, reason: str, agreement: dict | None = None) -> None:
        body = {"error": "escrow verification refused delivery", "detail": reason}
        if agreement is not None:
            body["agreement_status"] = agreement.get("status")
        self._send(code, json.dumps(body).encode(), "application/json")

    def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
        if self.path == "/":
            self._send(
                200,
                json.dumps(
                    {"service": "Court402 premium data seller", "endpoints": ["/premium/report"]}
                ).encode(),
                "application/json",
            )
            return

        if self.path == "/premium/report":
            proof = self.headers.get("X-PAYMENT", "")
            if not (proof.startswith("agreement=") and len(proof) > len("agreement=")):
                # x402 handshake: tell the buyer how to pay - via escrow.
                self._send(
                    402,
                    json.dumps(payment_requirements(), indent=2).encode(),
                    "application/json",
                )
                return

            agreement_id = proof[len("agreement="):].strip()
            agreement, err = read_agreement(agreement_id)
            if agreement is None:
                if err == "notfound":
                    self._refuse(403, "agreement not found in the escrow contract")
                else:
                    # Chain unreachable: fail closed, never deliver blind.
                    self._refuse(503, f"agreement not verifiable on-chain: {err}")
                return

            ok, reason = authenticate(agreement_id, agreement, self.headers)
            if not ok:
                self._refuse(403, reason, agreement)
                return

            ok, reason = check_terms(agreement)
            if not ok:
                self._refuse(403, reason, agreement)
                return

            ok, reason = record_delivery(agreement_id, agreement)
            if not ok:
                self._refuse(503, reason, agreement)
                return

            # Escrow proven, buyer authenticated, delivery hash recorded.
            self._send(200, RESOURCE_BODY, "application/json", {"X-Delivery-Hash": DELIVERY_HASH})
            return

        self._send(404, b'{"error": "not found"}', "application/json")

    def log_message(self, *args) -> None:  # keep the demo output clean
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8402
    print(f"Court402 seller listening on http://127.0.0.1:{port}")
    print(f"Escrow contract: {ESCROW_CONTRACT} (GenLayer StudioNet)")
    print(f"Seller address:  {SELLER_ADDRESS}")
    print(f"Delivery SHA-256: {DELIVERY_HASH}")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
