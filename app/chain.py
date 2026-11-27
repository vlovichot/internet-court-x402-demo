"""Thin wrapper over tools/court402.mjs - the app's door to GenLayer.

Every contract read/write goes through the genlayer-js bridge, so the
Python side stays standard-library only. The bridge prints one JSON
object; this module returns it as a dict and raises ChainError on any
failure (bridge error, timeout, bad output).
"""

import json
import os
import shutil
import subprocess

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIDGE = os.path.join(REPO_ROOT, "tools", "court402.mjs")
BRIDGE_CWD = os.path.join(REPO_ROOT, "tools")

ESCROW_CONTRACT = "0x007A336BD0B2FBA8EdcF7F465d8d604afe8f136c"
SELLER_ADDRESS = "0xc833fA7C02f5de5D5666A55aaBeB3752FBf24C9e"
BUYER_ADDRESS = "0x228EEfe0736Afc0e6FeD04b46B909b883769c660"


class ChainError(Exception):
    pass


def _run(args: list[str], timeout: int) -> dict:
    node = shutil.which("node")
    if not node:
        raise ChainError("node executable not found (needed for the chain bridge)")
    try:
        proc = subprocess.run(
            [node, BRIDGE, *args],
            cwd=BRIDGE_CWD,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise ChainError(f"chain bridge timed out after {timeout}s: {' '.join(args)}")
    out = (proc.stdout or "").strip().splitlines()
    if not out:
        raise ChainError(f"chain bridge produced no output: {(proc.stderr or '')[:200]}")
    try:
        data = json.loads(out[-1])
    except json.JSONDecodeError:
        raise ChainError(f"chain bridge returned unparsable output: {out[-1][:200]}")
    if proc.returncode != 0 or "error" in data:
        raise ChainError(str(data.get("error", f"bridge exit {proc.returncode}"))[:300])
    return data


def get_agreement(agreement_id: str) -> dict:
    """Read one agreement from the escrow contract (view call)."""
    return _run(["get", agreement_id], timeout=30)


def create_agreement(seller: str, terms: str, evidence_url: str, amount_gen: str) -> dict:
    """Buyer escrows GEN and opens a case. Returns {hash, agreementId, ...}."""
    return _run(["create", seller, terms, evidence_url, amount_gen], timeout=240)


def mark_delivered(agreement_id: str) -> dict:
    return _run(["mark", agreement_id], timeout=240)


def confirm_delivery(agreement_id: str) -> dict:
    return _run(["confirm", agreement_id], timeout=240)


def file_dispute(agreement_id: str, reason: str) -> dict:
    return _run(["dispute", agreement_id, reason], timeout=240)


def rule(agreement_id: str) -> dict:
    return _run(["rule", agreement_id], timeout=300)
