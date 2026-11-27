#!/usr/bin/env node
/**
 * Court402 chain bridge - the app's only door to GenLayer StudioNet.
 *
 * app/seller.py and app/buyer.py shell out to this script for every
 * contract read/write, so the escrow agreement - not the caller's word -
 * decides whether a delivery happens.
 *
 * Commands (all print one JSON object to stdout):
 *   get <agreementId>                          read one agreement
 *   create <seller> <terms> <evidenceUrl> <amountGEN>   buyer escrows GEN
 *   mark <agreementId>                         seller marks delivery
 *   confirm <agreementId>                      buyer confirms, escrow pays out
 *   dispute <agreementId> <reason>             buyer opens a dispute
 *   rule <agreementId>                         the Court judges + settles
 *   transfer <to> <amountGEN>                  plain GEN transfer (buyer key)
 *   balance <address>
 *
 * Keys live outside the repo in ~/.config/court402/keys.json (mode 600):
 *   { "buyer": {address, privateKey}, "seller": {address, privateKey} }
 */
import fs from 'node:fs';
import { createClient } from 'genlayer-js';
import { studionet } from 'genlayer-js/chains';
import { privateKeyToAccount } from 'viem/accounts';

export const ESCROW_CONTRACT = '0x007A336BD0B2FBA8EdcF7F465d8d604afe8f136c';
const KEYS_PATH = process.env.COURT402_KEYS || '/home/hatch/.config/court402/keys.json';

function loadKeys() {
  return JSON.parse(fs.readFileSync(KEYS_PATH, 'utf8'));
}

function clientFor(role) {
  const keys = loadKeys();
  const account = privateKeyToAccount(keys[role].privateKey);
  return createClient({ chain: studionet, account });
}

const readClient = () => createClient({ chain: studionet });

async function writeAndWait(client, functionName, args, value = 0n) {
  // genlayer-js 2.x: StudioNet requires explicit consensus fees.
  const est = await client.estimateTransactionFeesForWrite({
    address: ESCROW_CONTRACT,
    functionName,
    args,
    value,
  });
  const hash = await client.writeContract({
    address: ESCROW_CONTRACT,
    functionName,
    args,
    value,
    fees: { distribution: est.distribution, feeValue: est.feeValue },
  });
  const receipt = await client.waitForTransactionReceipt({
    hash,
    status: 'ACCEPTED',
    retries: 60,
    interval: 3000,
  });
  return { hash, status: receipt.status };
}

async function getAgreement(id) {
  return readClient().readContract({
    address: ESCROW_CONTRACT,
    functionName: 'get_agreement',
    args: [id],
  });
}

async function main() {
  const [cmd, ...rest] = process.argv.slice(2);
  let out;
  if (cmd === 'get') {
    out = await getAgreement(rest[0]);
  } else if (cmd === 'create') {
    const [seller, terms, evidenceUrl, amountGen] = rest;
    const client = clientFor('buyer');
    const value = BigInt(Math.round(parseFloat(amountGen) * 1e18));
    const before = await readClient().readContract({
      address: ESCROW_CONTRACT, functionName: 'agreement_count', args: [],
    });
    const res = await writeAndWait(client, 'create_agreement', [seller, terms, evidenceUrl], value);
    const after = await readClient().readContract({
      address: ESCROW_CONTRACT, functionName: 'agreement_count', args: [],
    });
    out = { ...res, agreementId: `case-${after}`, countBefore: String(before), countAfter: String(after) };
  } else if (cmd === 'mark') {
    out = await writeAndWait(clientFor('seller'), 'mark_delivered', [rest[0]]);
    out.agreement = await getAgreement(rest[0]);
  } else if (cmd === 'confirm') {
    out = await writeAndWait(clientFor('buyer'), 'confirm_delivery', [rest[0]]);
    out.agreement = await getAgreement(rest[0]);
  } else if (cmd === 'dispute') {
    out = await writeAndWait(clientFor('buyer'), 'file_dispute', [rest[0], rest[1]]);
    out.agreement = await getAgreement(rest[0]);
  } else if (cmd === 'rule') {
    out = await writeAndWait(clientFor('buyer'), 'rule', [rest[0]]);
    out.agreement = await getAgreement(rest[0]);
  } else if (cmd === 'transfer') {
    const client = clientFor('buyer');
    const value = BigInt(Math.round(parseFloat(rest[1]) * 1e18));
    const hash = await client.sendTransaction({ to: rest[0], value });
    out = { hash };
  } else if (cmd === 'balance') {
    const bal = await readClient().getBalance({ address: rest[0] });
    out = { address: rest[0], wei: bal.toString(), gen: Number(bal) / 1e18 };
  } else {
    console.error('unknown command');
    process.exit(2);
  }
  console.log(JSON.stringify(out, (k, v) => (typeof v === 'bigint' ? v.toString() : v)));
}

main().catch((e) => {
  console.log(JSON.stringify({ error: String(e).slice(0, 500) }));
  process.exit(1);
});
