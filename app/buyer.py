#!/usr/bin/env python3
"""
Court402 demo buyer - walks the x402 handshake against app/seller.py,
driving the Court402 escrow contract on GenLayer StudioNet for real
(every step below is an actual contract read/write via app/chain.py ->
tools/court402.mjs, not a printed instruction).

Step 1 (no arguments):
    Requests the premium resource, receives HTTP 402, and prints the
    payment requirements - delivery terms, evidence URL, seller, price.

Step 2 (--create):
    Calls create_agreement(seller, terms, evidenceUrl) on the escrow
    contract with 0.1 GEN from the buyer account. The new agreement id
    is read back from the creation transaction's own execution result
    (the contract returns it), not from the contract's global count.

Step 3 (--agreement case-N):
    Re-requests the resource with the X-PAYMENT proof header, now also
    authenticated as the buyer: an EIP-191 signature over
    "Court402 delivery request\\nAgreement: <id>\\nTimestamp: <unix>"
    in X-BUYER-SIGNATURE / X-BUYER-TIMESTAMP. The seller verifies the
    agreement AND the signature against the chain before delivering,
    and records the delivered response's SHA-256 in the contract. On
    HTTP 200 the exact delivered bytes are saved to delivered.json and
    their SHA-256 is checked against the seller's X-Delivery-Hash.

Then either:
    --confirm case-N            happy path: confirm_delivery releases
                                the escrow to the seller.
    --dispute case-N --reason   opens a dispute, stating the SHA-256 of
                                the response actually received (read
                                from delivered.json; override with
                                --evidence-hash, or --no-evidence when
                                claiming nothing was delivered). --rule
                                then lets the Internet Court judge: a
                                dispute whose evidence hash does not
                                match the recorded delivery hash is
                                dismissed, otherwise the jury fetches
                                the evidence URL, judges, and settles.

Usage:
    python3 app/seller.py 8402 &        # in another terminal
    python3 app/buyer.py
    python3 app/buyer.py --create
    python3 app/buyer.py --agreement case-1
    python3 app/buyer.py --confirm case-1
"""

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chain  # noqa: E402

BASE = "http://127.0.0.1:8402"
DELIVERED_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "delivered.json")


def get_raw(path: str, headers: dict | None = None) -> tuple[int, bytes, dict]:
    req = urllib.request.Request(BASE + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read(), {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as e:
        return e.code, e.read(), {k.lower(): v for k, v in e.headers.items()}


def get(path: str, headers: dict | None = None) -> tuple[int, dict]:
    status, raw, _ = get_raw(path, headers)
    return status, json.loads(raw)


def auth_headers(agreement_id: str) -> dict:
    """Prove to the seller that this requester is the agreement's buyer."""
    ts = str(int(time.time()))
    message = f"Court402 delivery request\nAgreement: {agreement_id}\nTimestamp: {ts}"
    sig = chain.sign_message("buyer", message)
    return {
        "X-PAYMENT": f"agreement={agreement_id}",
        "X-BUYER-ADDRESS": sig["address"],
        "X-BUYER-SIGNATURE": sig["signature"],
        "X-BUYER-TIMESTAMP": ts,
    }


def delivered_hash() -> str | None:
    """SHA-256 of the exact bytes the seller delivered, if saved."""
    if not os.path.exists(DELIVERED_PATH):
        return None
    with open(DELIVERED_PATH, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def print_agreement(agreement_id: str) -> None:
    a = chain.get_agreement(agreement_id)
    print(f"On-chain agreement {a['id']}: status={a['status']} "
          f"amount={int(a['amount']) / 1e18} GEN buyer={a['buyer']} seller={a['seller']}")
    if a.get("delivery_hash"):
        print(f"  recorded delivery hash: {a['delivery_hash']}")
    if a.get("verdict"):
        print(f"  verdict={a['verdict']} - {a['verdict_summary']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--create", action="store_true", help="escrow 0.1 GEN and open an agreement")
    ap.add_argument("--agreement", help="agreement id, e.g. case-1: fetch the resource, authenticated as buyer")
    ap.add_argument("--confirm", metavar="ID", help="confirm delivery, releasing the escrow")
    ap.add_argument("--dispute", metavar="ID", help="file a dispute for this agreement")
    ap.add_argument("--reason", default="", help="dispute reason (with --dispute)")
    ap.add_argument("--evidence-hash", default=None,
                    help="sha256 of the received response (default: hash of delivered.json)")
    ap.add_argument("--no-evidence", action="store_true",
                    help="dispute claiming no usable evidence (empty evidence hash)")
    ap.add_argument("--rule", metavar="ID", help="ask the Court to rule on a disputed agreement")
    args = ap.parse_args()

    if args.create:
        status, body = get("/premium/report")
        req = body["accepts"][0]
        print(f"GET /premium/report -> HTTP {status} (payment requirements received)")
        print(f"Creating agreement on {req['escrowContract']} ...")
        res = chain.create_agreement(req["seller"], req["terms"], req["evidenceUrl"], req["amount"])
        print(f"create_agreement accepted: tx={res['hash']}")
        print(f"New agreement id (from the creation transaction itself): {res['agreementId']}")
        print_agreement(res["agreementId"])
        print(f"\nNext: python3 app/buyer.py --agreement {res['agreementId']}")
        return

    if args.confirm:
        res = chain.confirm_delivery(args.confirm)
        print(f"confirm_delivery accepted: tx={res['hash']}")
        print_agreement(args.confirm)
        return

    if args.dispute:
        if not args.reason:
            print("--dispute needs --reason \"...\"")
            return
        if args.no_evidence:
            evidence_hash = ""
        elif args.evidence_hash is not None:
            evidence_hash = args.evidence_hash
        else:
            evidence_hash = delivered_hash()
            if evidence_hash is None:
                print("no delivered.json found - run --agreement first, or pass "
                      "--evidence-hash / --no-evidence")
                return
        res = chain.file_dispute(args.dispute, args.reason, evidence_hash)
        print(f"file_dispute accepted: tx={res['hash']} (evidence hash: {evidence_hash or '<none>'})")
        print_agreement(args.dispute)
        print(f"\nNext: python3 app/buyer.py --rule {args.dispute}")
        return

    if args.rule:
        res = chain.rule(args.rule)
        print(f"rule accepted: tx={res['hash']}")
        print_agreement(args.rule)
        return

    if not args.agreement:
        status, body = get("/premium/report")
        print(f"GET /premium/report -> HTTP {status}")
        print(json.dumps(body, indent=2))
        print("\nNext step: python3 app/buyer.py --create")
        print("(escrows 0.1 GEN in the Court402 contract on GenLayer StudioNet)")
        return

    status, raw, headers = get_raw("/premium/report", auth_headers(args.agreement))
    print(f"GET /premium/report (X-PAYMENT: agreement={args.agreement}, buyer-signed) -> HTTP {status}")
    try:
        print(json.dumps(json.loads(raw), indent=2))
    except json.JSONDecodeError:
        print(raw.decode(errors="replace"))
    if status == 200:
        with open(DELIVERED_PATH, "wb") as f:
            f.write(raw)
        local_hash = hashlib.sha256(raw).hexdigest()
        print(f"\nDelivered resource saved to delivered.json. Its SHA-256: {local_hash}")
        print(f"Seller's X-Delivery-Hash header: {headers.get('x-delivery-hash')}")
        print("Hashes match." if headers.get("x-delivery-hash") == local_hash
              else "WARNING: delivered bytes do not match the recorded delivery hash.")
        print(f"Happy path: python3 app/buyer.py --confirm {args.agreement}")
        print(f"Dispute path: python3 app/buyer.py --dispute {args.agreement} --reason \"...\"")
    else:
        print("\nSeller refused delivery - see the detail above.")


if __name__ == "__main__":
    main()
