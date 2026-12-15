#!/usr/bin/env node
/**
 * Court402 repository checks - the three properties the Portal review
 * of submission 242564e3 asked to be shown, exercised end-to-end
 * against the real Court402 contract on GenLayer StudioNet and a real
 * seller process (app/seller.py, spawned on a scratch port):
 *
 *   A1. Substituted evidence cannot overturn a recorded valid delivery:
 *       a dispute presenting a different hash than the recorded
 *       delivery hash is dismissed and the escrow is RELEASED.
 *   A2. Unavailable evidence cannot overturn a recorded valid delivery:
 *       same outcome when the dispute presents no evidence hash at all.
 *   B.  A different requester cannot reuse the buyer's case ID:
 *       delivery requests without a signature, with the seller's
 *       signature, or with a stale buyer signature are refused (403);
 *       only the buyer's fresh signature is served (200).
 *   A3. Fetched evidence substituted after delivery: buyer disputes
 *       with the correct delivery hash but the evidence URL serves
 *       other content; the Court hashes what it fetched and dismisses.
 *   A4. Fetched evidence hashing to the recorded delivery hash passes
 *       the gate and is judged by the jury on its merits.
 *   C.  Concurrent creations return the correct cases: three parallel
 *       create_agreement calls each return - from their own
 *       transaction - the id of the agreement they actually created
 *       (ids distinct, on-chain terms match the intended creation).
 *
 * Run:  node tests/checks.mjs        (takes a few minutes; StudioNet
 * writes are real, escrows are settled back to the seller at the end
 * of each check). Prints PASS/FAIL per assertion; exit 1 on any FAIL.
 */
import { execFile, spawn } from 'node:child_process';
import { promisify } from 'node:util';
import crypto from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const run = promisify(execFile);
const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const BRIDGE = path.join(ROOT, 'tools', 'court402.mjs');
const PORT = 8417;
const BASE = `http://127.0.0.1:${PORT}`;

const SELLER = '0xc833fA7C02f5de5D5666A55aaBeB3752FBf24C9e';
const BUYER = '0x228EEfe0736Afc0e6FeD04b46B909b883769c660';
const TERMS =
  'The premium report must contain: the BTC price, the ETH price, and a ' +
  'one-line market sentiment, all dated 2026-11-16.';
const EVIDENCE_URL =
  'https://vlovichot.github.io/internet-court-x402-demo/evidence/good-delivery.txt';

let failures = 0;
function check(name, ok, detail = '') {
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? ' - ' + detail : ''}`);
  if (!ok) failures++;
}

async function bridge(...args) {
  const { stdout } = await run('node', [BRIDGE, ...args], {
    cwd: path.join(ROOT, 'tools'),
    timeout: 360_000,
    maxBuffer: 4 * 1024 * 1024,
  });
  const lines = stdout.trim().split('\n');
  const out = JSON.parse(lines[lines.length - 1]);
  if (out.error) throw new Error(`bridge ${args[0]}: ${out.error}`);
  return out;
}

const sha256 = (s) => crypto.createHash('sha256').update(s).digest('hex');
const nowTs = () => String(Math.floor(Date.now() / 1000));

async function signedFetch(id, role, tsOverride) {
  const ts = tsOverride ?? nowTs();
  const message = `Court402 delivery request\nAgreement: ${id}\nTimestamp: ${ts}`;
  const { address, signature } = await bridge('sign', role, message);
  const resp = await fetch(`${BASE}/premium/report`, {
    headers: {
      'X-PAYMENT': `agreement=${id}`,
      'X-BUYER-ADDRESS': address,
      'X-BUYER-SIGNATURE': signature,
      'X-BUYER-TIMESTAMP': ts,
    },
  });
  return { status: resp.status, body: await resp.text(), hash: resp.headers.get('x-delivery-hash') };
}

async function createCase(amountGen, terms = TERMS, evidenceUrl = EVIDENCE_URL) {
  const res = await bridge('create', SELLER, terms, evidenceUrl, amountGen);
  if (res.idSource !== 'creation-transaction-return') {
    throw new Error('agreement id did not come from the creation transaction');
  }
  return res.agreementId;
}

/**
 * Concurrent submissions from one account can collide on the account
 * nonce (an EVM transport property, unrelated to id assignment): the
 * losing transaction never lands. Resubmit those; landed creations
 * still overlap in flight, which is what check C exercises.
 */
async function createCaseConcurrent(amountGen, terms) {
  for (let attempt = 1; ; attempt++) {
    try {
      return await createCase(amountGen, terms);
    } catch (e) {
      if (!/nonce/i.test(e.message) || attempt >= 6) throw e;
      await new Promise((r) => setTimeout(r, 2000 + Math.random() * 3000));
    }
  }
}

async function deliverAndDispute(evidenceHash, label, evidenceUrl) {
  const id = await createCase('0.1', TERMS, evidenceUrl);
  const got = await signedFetch(id, 'buyer');
  check(`${label}: buyer-authenticated delivery succeeds`, got.status === 200, `HTTP ${got.status}`);
  const agreement = await bridge('get', id);
  check(
    `${label}: delivery hash recorded on-chain and matches the served bytes`,
    agreement.delivery_hash === sha256(got.body) && agreement.delivery_hash === got.hash,
  );
  await bridge('dispute', id, `${label}: buyer disputes the delivery`, evidenceHash);
  const ruled = await bridge('rule', id);
  return { id, ruled: ruled.agreement };
}

async function main() {
  const seller = spawn('python3', [path.join(ROOT, 'app', 'seller.py'), String(PORT)], {
    cwd: ROOT,
    stdio: 'ignore',
  });
  try {
    for (let i = 0; i < 30; i++) {
      try {
        const r = await fetch(`${BASE}/`);
        if (r.ok) break;
      } catch {}
      await new Promise((r) => setTimeout(r, 1000));
    }

    // --- A1: substituted evidence -------------------------------------
    const a1 = await deliverAndDispute(sha256('a response the seller never delivered'), 'A1 substituted evidence');
    check(
      'A1: substituted evidence cannot overturn a recorded valid delivery',
      a1.ruled.status === 'RULED_RELEASE' && a1.ruled.verdict === 'RELEASE',
      `${a1.id} -> ${a1.ruled.status}`,
    );

    // --- A2: unavailable evidence --------------------------------------
    const a2 = await deliverAndDispute('', 'A2 unavailable evidence');
    check(
      'A2: unavailable evidence cannot overturn a recorded valid delivery',
      a2.ruled.status === 'RULED_RELEASE' && a2.ruled.verdict === 'RELEASE',
      `${a2.id} -> ${a2.ruled.status}`,
    );

    // --- A3: fetched evidence substituted after delivery --------------
    // Buyer disputes with the CORRECT delivery hash, but the evidence
    // URL serves different content (bad-delivery page). The Court must
    // hash what it fetched, see the mismatch, and dismiss - the jury
    // must never judge substituted evidence.
    const probeId = await createCase('0.1');
    const probe = await signedFetch(probeId, 'buyer');
    const realHash = sha256(probe.body);
    await bridge('confirm', probeId);
    const badUrl = EVIDENCE_URL.replace('good-delivery.txt', 'bad-delivery.html');
    const a3 = await deliverAndDispute(realHash, 'A3 fetched-evidence substituted', badUrl);
    check(
      'A3: substituted fetched evidence cannot overturn a recorded delivery',
      a3.ruled.status === 'RULED_RELEASE' && a3.ruled.verdict === 'RELEASE' &&
        /does not hash to the recorded delivery hash/.test(a3.ruled.verdict_summary),
      `${a3.id} -> ${a3.ruled.status}: ${a3.ruled.verdict_summary}`,
    );

    // --- A4: fetched evidence matches the delivery hash ---------------
    // Same correct-hash dispute, evidence URL serving the exact
    // delivered text: the hash gate passes and the jury judges the
    // verified content (terms are met, so RELEASE via TERMS_MET).
    const a4 = await deliverAndDispute(realHash, 'A4 fetched-evidence matches');
    check(
      'A4: hash-matching fetched evidence reaches the jury and releases',
      a4.ruled.status === 'RULED_RELEASE' && a4.ruled.verdict === 'RELEASE' &&
        /matches the agreed terms/.test(a4.ruled.verdict_summary),
      `${a4.id} -> ${a4.ruled.status}: ${a4.ruled.verdict_summary}`,
    );

    // --- B: a different requester cannot reuse the buyer's case ID -----
    const bId = await createCase('0.1');
    const noSig = await fetch(`${BASE}/premium/report`, { headers: { 'X-PAYMENT': `agreement=${bId}` } });
    check('B: unsigned delivery request is refused', noSig.status === 403, `HTTP ${noSig.status}`);

    const sellerSigned = await signedFetch(bId, 'seller');
    check(
      "B: the seller's signature cannot fetch the buyer's case",
      sellerSigned.status === 403,
      `HTTP ${sellerSigned.status}`,
    );

    const stale = await signedFetch(bId, 'buyer', String(Math.floor(Date.now() / 1000) - 3600));
    check('B: a stale buyer signature is refused', stale.status === 403, `HTTP ${stale.status}`);

    const legit = await signedFetch(bId, 'buyer');
    check("B: the buyer's fresh signature is served", legit.status === 200, `HTTP ${legit.status}`);
    const settled = await bridge('confirm', bId);
    check('B: case settles normally afterwards', settled.agreement.status === 'RELEASED', bId);

    // --- C: concurrent creations return the correct cases --------------
    // Settle leftovers from any earlier aborted run of this check.
    const all = await bridge('list');
    for (const a of Object.values(all)) {
      if (a.status === 'OPEN' && a.terms.startsWith('Concurrency check')) {
        await bridge('confirm', a.id).catch(() => {});
      }
    }
    const markers = [0, 1, 2].map((i) => `Concurrency check ${i} ${crypto.randomBytes(4).toString('hex')}`);
    const created = await Promise.all(markers.map((m) => createCaseConcurrent('0.01', m)));
    check('C: concurrent creations return distinct ids', new Set(created).size === 3, created.join(', '));
    let allMatch = true;
    for (let i = 0; i < 3; i++) {
      const a = await bridge('get', created[i]);
      if (a.terms !== markers[i] || a.buyer.toLowerCase() !== BUYER.toLowerCase()) allMatch = false;
      await bridge('confirm', created[i]); // settle the 0.01 GEN escrow
    }
    check('C: each returned id is the case its own transaction created', allMatch);
  } finally {
    seller.kill();
  }

  console.log(failures === 0 ? '\nALL CHECKS PASSED' : `\n${failures} CHECK(S) FAILED`);
  process.exit(failures === 0 ? 0 : 1);
}

main().catch((e) => {
  console.error('checks aborted:', e.message);
  process.exit(1);
});
