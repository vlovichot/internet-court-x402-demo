#!/usr/bin/env python3
"""
Court402 demo seller - a minimal x402-style paid API with escrow checks.

The seller agent offers a premium market report. Instead of asking for a
direct wallet payment, its 402 response points the buyer at the Court402
escrow contract on GenLayer StudioNet: the buyer locks GEN in the
contract with delivery terms + an evidence URL, then re-requests the
resource with an X-PAYMENT proof header carrying the agreement id.

The seller does NOT take the header on faith. Before delivering, it reads
the agreement back from the contract (app/chain.py -> tools/court402.mjs)
and delivers only if the on-chain record proves all of:
  - the agreement exists in the Court402 escrow contract,
  - it names THIS seller as the payee,
  - the escrowed amount covers the price (0.1 GEN),
  - its status is OPEN or DELIVERED (not settled, not ruled on),
  - the locked terms are exactly the terms offered in the 402 response.
Anything else - an unknown id, someone else's agreement, an underfunded
or already-settled case - is refused with 403, and if the chain cannot
be read the seller fails closed with 503 instead of delivering.

Run:  python3 app/seller.py [port]        (default 8402)
Then: python3 app/buyer.py                (walks the handshake)

Python standard library only; chain access shells out to the Node
bridge in tools/ (genlayer-js).
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chain  # noqa: E402

ESCROW_CONTRACT = chain.ESCROW_CONTRACT
SELLER_ADDRESS = chain.SELLER_ADDRESS
PRICE_WEI = 100_000_000_000_000_000  # 0.1 GEN

TERMS = (
    "The premium report must contain: the BTC price, the ETH price, and a "
    "one-line market sentiment, all dated 2026-11-16."
)

EVIDENCE_URL = (
    "https://vlovichot.github.io/internet-court-x402-demo"
    "/evidence/good-delivery.html"
)

RESOURCE = {
    "report": "Court402 premium market snapshot",
    "date": "2026-11-16",
    "BTC": "$97,240",
    "ETH": "$3,412",
    "sentiment": "Cautiously bullish - ETF inflows positive for a 6th day.",
}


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
                    "request with header 'X-PAYMENT: agreement=<case-id>'. "
                    "The seller verifies the agreement on-chain before "
                    "delivering."
                ),
            }
        ],
    }


def verify_agreement(agreement_id: str) -> tuple[bool, str, dict | None]:
    """Check an X-PAYMENT agreement id against the escrow contract.

    Returns (ok, reason, agreement). Fails closed: any chain error is a
    refusal, never a delivery.
    """
    try:
        agreement = chain.get_agreement(agreement_id)
    except chain.ChainError as e:
        if "execution failed" in str(e):
            # The contract reverts on unknown ids: no such agreement.
            return False, "agreement not found in the escrow contract", None
        return False, f"agreement not verifiable on-chain: {e}", None
    if agreement.get("seller", "").lower() != SELLER_ADDRESS.lower():
        return False, "agreement names a different seller", agreement
    try:
        amount = int(agreement.get("amount", 0))
    except (TypeError, ValueError):
        return False, "agreement amount unreadable", agreement
    if amount < PRICE_WEI:
        return False, f"escrowed amount {amount} wei is below the 0.1 GEN price", agreement
    if agreement.get("status") not in ("OPEN", "DELIVERED"):
        return False, f"agreement status is {agreement.get('status')}, not deliverable", agreement
    if agreement.get("terms") != TERMS:
        return False, "agreement terms do not match the offered terms", agreement
    return True, "verified on-chain", agreement


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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
            if proof.startswith("agreement=") and len(proof) > len("agreement="):
                agreement_id = proof[len("agreement="):].strip()
                ok, reason, agreement = verify_agreement(agreement_id)
                if ok:
                    # Escrow proven on GenLayer: deliver the resource.
                    self._send(200, json.dumps(RESOURCE, indent=2).encode(), "application/json")
                elif agreement is None and reason.startswith("agreement not found"):
                    self._send(
                        403,
                        json.dumps({"error": "escrow verification refused delivery", "detail": reason}).encode(),
                        "application/json",
                    )
                elif agreement is None:
                    # Chain unreachable: fail closed, never deliver blind.
                    self._send(
                        503,
                        json.dumps({"error": "escrow verification failed", "detail": reason}).encode(),
                        "application/json",
                    )
                else:
                    self._send(
                        403,
                        json.dumps(
                            {
                                "error": "escrow verification refused delivery",
                                "detail": reason,
                                "agreement_status": (agreement or {}).get("status"),
                            }
                        ).encode(),
                        "application/json",
                    )
            else:
                # x402 handshake: tell the buyer how to pay - via escrow.
                self._send(
                    402,
                    json.dumps(payment_requirements(), indent=2).encode(),
                    "application/json",
                )
            return

        self._send(404, b'{"error": "not found"}', "application/json")

    def log_message(self, *args) -> None:  # keep the demo output clean
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8402
    print(f"Court402 seller listening on http://127.0.0.1:{port}")
    print(f"Escrow contract: {ESCROW_CONTRACT} (GenLayer StudioNet)")
    print(f"Seller address:  {SELLER_ADDRESS}")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
