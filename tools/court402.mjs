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
 *   list                                       read all agreements
 *   create <seller> <terms> <evidenceUrl> <amountGEN>   buyer escrows GEN;
 *        the new agreement id is read back from the creation
 *        transaction's own execution result, never from a global count
 *   mark <agreementId> <deliveryHash>          seller records delivery,
 *        bound to the delivered response's sha256
 *   confirm <agreementId>                      buyer confirms, escrow pays out
 *   dispute <agreementId> <reason> <evidenceHash>   buyer opens a dispute,
 *        stating the sha256 of the response it actually received
 *   rule <agreementId>                         the Court judges + settles
 *   sign <buyer|seller> <message>              EIP-191 sign a message
 *   verify <message> <signature>               recover the signer's address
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
import { recoverMessageAddress } from 'viem';

export const ESCROW_CONTRACT =
  process.env.COURT402_CONTRACT || '0x1bcF9eCd822afb79fd97C65DD98e2F1A63D1ad39';
const KEYS_PATH = process.env.COURT402_KEYS || '/home/hatch/.config/court402/keys.json';

function loadKeys() {
  return JSON.parse(fs.readFileSync(KEYS_PATH, 'utf8'));
}

function accountFor(role) {
  const keys = loadKeys();
  return privateKeyToAccount(keys[role].privateKey);
}

function clientFor(role) {
  return createClient({ chain: studionet, account: accountFor(role) });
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

/**
 * Read a write transaction's return value from the transaction itself:
 * the leader receipt's execution payload. Used to learn the agreement
 * id a create_agreement call produced - from its own transaction,
 * never from the contract's global agreement count.
 */
async function returnValueFromTx(client, hash) {
  for (let i = 0; i < 12; i++) {
    const tx = await client.getTransaction({ hash });
    const lr = tx?.consensus_data?.leader_receipt;
    const first = Array.isArray(lr) ? lr[0] : lr;
    const readable = first?.result?.payload?.readable;
    if (readable) {
      try {
        return JSON.parse(readable);
      } catch {
        return readable;
      }
    }
    await new Promise((r) => setTimeout(r, 3000));
  }
  throw new Error('could not read the return value from transaction ' + hash);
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
  } else if (cmd === 'list') {
    out = await readClient().readContract({
      address: ESCROW_CONTRACT,
      functionName: 'get_agreements',
      args: [],
    });
  } else if (cmd === 'create') {
    const [seller, terms, evidenceUrl, amountGen] = rest;
    const client = clientFor('buyer');
    const value = BigInt(Math.round(parseFloat(amountGen) * 1e18));
    const res = await writeAndWait(client, 'create_agreement', [seller, terms, evidenceUrl], value);
    const agreementId = await returnValueFromTx(client, res.hash);
    out = { ...res, agreementId, idSource: 'creation-transaction-return' };
  } else if (cmd === 'mark') {
    out = await writeAndWait(clientFor('seller'), 'mark_delivered', [rest[0], rest[1]]);
    out.agreement = await getAgreement(rest[0]);
  } else if (cmd === 'confirm') {
    out = await writeAndWait(clientFor('buyer'), 'confirm_delivery', [rest[0]]);
    out.agreement = await getAgreement(rest[0]);
  } else if (cmd === 'dispute') {
    out = await writeAndWait(clientFor('buyer'), 'file_dispute', [rest[0], rest[1], rest[2] ?? '']);
    out.agreement = await getAgreement(rest[0]);
  } else if (cmd === 'rule') {
    out = await writeAndWait(clientFor('buyer'), 'rule', [rest[0]]);
    out.agreement = await getAgreement(rest[0]);
  } else if (cmd === 'sign') {
    const account = accountFor(rest[0]);
    const signature = await account.signMessage({ message: rest[1] });
    out = { address: account.address, signature };
  } else if (cmd === 'verify') {
    const address = await recoverMessageAddress({ message: rest[0], signature: rest[1] });
    out = { address };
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
