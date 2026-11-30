#!/usr/bin/env node
/** One-off: deploy contracts/AgentEscrowCourt.py (v3) to StudioNet. */
import fs from 'node:fs';
import { createClient } from 'genlayer-js';
import { studionet } from 'genlayer-js/chains';
import { privateKeyToAccount } from 'viem/accounts';

const keys = JSON.parse(fs.readFileSync('/home/hatch/.config/court402/keys.json', 'utf8'));
const account = privateKeyToAccount(keys.buyer.privateKey);
const client = createClient({ chain: studionet, account });
const code = fs.readFileSync(new URL('../contracts/AgentEscrowCourt.py', import.meta.url), 'utf8');

const safe = (v) => JSON.stringify(v, (k, x) => (typeof x === 'bigint' ? x.toString() : x));

const est = await client.estimateTransactionFees();
const hash = await client.deployContract({
  code,
  args: [],
  fees: { distribution: est.distribution, feeValue: est.feeValue },
});
console.log('deploy tx:', hash);
const receipt = await client.waitForTransactionReceipt({ hash, status: 'ACCEPTED', retries: 60, interval: 3000 });
console.log('receipt status:', receipt.status);
console.log('receipt keys:', Object.keys(receipt).join(','));
console.log('receipt:', String(safe(receipt)).slice(0, 800));
const tx = await client.getTransaction({ hash });
const hunt = (o, path) => {
  if (!o || typeof o !== 'object') return;
  for (const [k, v] of Object.entries(o)) {
    if (/contract_address|deployed/i.test(k)) console.log('FOUND', path + '.' + k, '=', String(safe(v)).slice(0, 120));
    if (typeof v === 'object') hunt(v, path + '.' + k);
  }
};
hunt(tx, 'tx');
console.log('tx.to_address:', tx.to_address, '| tx.recipient:', tx.recipient, '| tx.data?.contract_address:', tx.data?.contract_address);
