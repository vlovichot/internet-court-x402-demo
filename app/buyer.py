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
    contract with 0.1 GEN from the buyer account and prints the new
    agreement id once the transaction is accepted by consensus.

Step 3 (--agreement case-N):
    Re-requests the resource with the X-PAYMENT proof header. The seller
    verifies the agreement on-chain before delivering; on HTTP 200 the
    delivered resource is saved to delivered.json.

Then either:
    --confirm case-N            happy path: confirm_delivery releases
                                the escrow to the seller.
    --dispute case-N --reason   opens a dispute; --rule case-N then
                                lets the Internet Court fetch the
                                evidence URL, judge, and settle.

Usage:
    python3 app/seller.py 8402 &        # in another terminal
    python3 app/buyer.py
    python3 app/buyer.py --create
    python3 app/buyer.py --agreement case-3
    python3 app/buyer.py --confirm case-3
"""

import argparse
import json
import os
import sys
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chain  # noqa: E402

BASE = "http://127.0.0.1:8402"


def get(path: str, headers: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(BASE + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def print_agreement(agreement_id: str) -> None:
    a = chain.get_agreement(agreement_id)
    print(f"On-chain agreement {a['id']}: status={a['status']} "
          f"amount={int(a['amount']) / 1e18} GEN buyer={a['buyer']} seller={a['seller']}")
    if a.get("verdict"):
        print(f"  verdict={a['verdict']} - {a['verdict_summary']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--create", action="store_true", help="escrow 0.1 GEN and open an agreement")
    ap.add_argument("--agreement", help="agreement id, e.g. case-3: fetch the resource with proof")
    ap.add_argument("--confirm", metavar="ID", help="confirm delivery, releasing the escrow")
    ap.add_argument("--dispute", metavar="ID", help="file a dispute for this agreement")
    ap.add_argument("--reason", default="", help="dispute reason (with --dispute)")
    ap.add_argument("--rule", metavar="ID", help="ask the Court to rule on a disputed agreement")
    args = ap.parse_args()

    if args.create:
        status, body = get("/premium/report")
        req = body["accepts"][0]
        print(f"GET /premium/report -> HTTP {status} (payment requirements received)")
        print(f"Creating agreement on {req['escrowContract']} ...")
        res = chain.create_agreement(req["seller"], req["terms"], req["evidenceUrl"], req["amount"])
        print(f"create_agreement accepted: tx={res['hash']}")
        print(f"New agreement id: {res['agreementId']}")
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
        res = chain.file_dispute(args.dispute, args.reason)
        print(f"file_dispute accepted: tx={res['hash']}")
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

    status, body = get("/premium/report", {"X-PAYMENT": f"agreement={args.agreement}"})
    print(f"GET /premium/report (X-PAYMENT: agreement={args.agreement}) -> HTTP {status}")
    print(json.dumps(body, indent=2))
    if status == 200:
        with open("delivered.json", "w") as f:
            json.dump(body, f, indent=2)
        print("\nDelivered resource saved to delivered.json.")
        print(f"Happy path: python3 app/buyer.py --confirm {args.agreement}")
        print(f"Dispute path: python3 app/buyer.py --dispute {args.agreement} --reason \"...\"")
    else:
        print("\nSeller refused delivery - see the on-chain verification detail above.")


if __name__ == "__main__":
    main()
