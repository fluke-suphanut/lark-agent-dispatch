'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { parseTrustedMessage } = require('./n8n/parse_lark_event');

const CHAT_URL = process.env.LLM_CHAT_URL || 'http://localhost:4000/v1/chat/completions';
const MODEL = process.env.LLM_MODEL || 'local-model';

function readSecrets(filePath, { requireModelKey = true } = {}) {
  if (!filePath) throw new Error('LARK_DISPATCH_DIRECT_SECRETS_FILE is required');
  const stats = fs.statSync(filePath);
  if (!stats.isFile() || (stats.mode & 0o077) !== 0) throw new Error('Bot secrets file must be an owner-only file');
  const entries = {};
  for (const line of fs.readFileSync(filePath, 'utf8').split(/\r?\n/)) {
    const match = line.match(/^\s*(LARK_APP_ID|LARK_APP_SECRET|LITELLM_API_KEY)\s*=\s*(.*)$/);
    if (match) entries[match[1]] = match[2].trim().replace(/^(['"])(.*)\1$/, '$2');
  }
  const required = ['LARK_APP_ID', 'LARK_APP_SECRET'];
  for (const name of required) {
    if (!entries[name]) throw new Error(`Missing ${name} in bot secrets file`);
  }
  const modelKey = entries.LITELLM_API_KEY;
  if (requireModelKey && !modelKey) throw new Error('Missing LITELLM_API_KEY in bot secrets file');
  if (!entries.LARK_APP_ID.startsWith('cli_') ||
      (requireModelKey && !modelKey.startsWith('sk-'))) {
    throw new Error('Bot app ID or LiteLLM key has an unexpected format');
  }
  return { ...entries, LITELLM_API_KEY: modelKey };
}

function backend(payload, timeoutMs = 7000, pythonModule = 'lark_dispatch.direct_backend') {
  return new Promise((resolve, reject) => {
    const child = spawn(process.env.LARK_DISPATCH_PYTHON || 'python3', ['-m', pythonModule], {
      cwd: __dirname,
      env: { ...process.env, PYTHONPATH: path.join(__dirname, 'src') },
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    let output = '';
    const timer = setTimeout(() => child.kill('SIGKILL'), timeoutMs);
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', chunk => {
      output += chunk;
      if (output.length > 16_384) child.kill('SIGKILL');
    });
    child.on('error', error => { clearTimeout(timer); reject(error); });
    child.on('close', code => {
      clearTimeout(timer);
      if (code !== 0) return reject(new Error('Local review queue failed'));
      try { resolve(JSON.parse(output)); }
      catch { reject(new Error('Local review queue returned invalid JSON')); }
    });
    child.stdin.end(JSON.stringify(payload));
  });
}

const chiefBackend = (payload, timeoutMs) => backend(payload, timeoutMs, 'lark_dispatch.chief_backend');

async function askModel(question, key, fetchImpl = fetch) {
  const response = await fetchImpl(CHAT_URL, {
    method: 'POST',
    headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ model: MODEL, temperature: 0.2, max_tokens: 700,
      messages: [
        { role: 'system', content: 'คุณเป็นผู้ช่วยงานส่วนตัว ตอบกระชับเป็นภาษาไทย ห้ามอ้างว่าทำงานใน Orca แล้วถ้าไม่มีผลจริง ห้ามเปิดเผย secrets' },
        { role: 'user', content: question },
      ] }),
    signal: AbortSignal.timeout(30_000),
  });
  if (!response.ok) throw new Error(`LiteLLM HTTP ${response.status}`);
  const result = await response.json();
  const content = result.choices?.[0]?.message?.content;
  if (typeof content !== 'string' || !content.trim()) throw new Error('LiteLLM returned no text');
  return content.slice(0, 1500);
}

async function sendText(client, openId, text, uuid) {
  const call = client.im.v1.message.create({
    params: { receive_id_type: 'open_id' },
    data: { receive_id: openId, msg_type: 'text', content: JSON.stringify({ text }), ...(uuid ? { uuid } : {}) },
  });
  let timer;
  const timeout = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Lark send timeout')), 10_000); });
  let result;
  try { result = await Promise.race([call, timeout]); }
  finally { clearTimeout(timer); }
  if (result.code !== 0) throw new Error(`Lark send failed: ${result.code}`);
}

async function deliverCompletion(owner, client, backendFn = backend) {
  const result = await backendFn({ op: 'poll_completions' }, 15_000);
  if (!result.notification) return;
  await sendText(client, owner, result.notification.reply_text);
  await backendFn({ op: 'ack_completion', request_id: result.notification.request_id });
}

async function handleEvent(event, config, client) {
  const request = parseTrustedMessage(event, { allowedOpenId: config.owner });
  if (request.action === 'ignore') return;
  const result = await backend({ op: 'process', request });
  if (result.duplicate) return;
  let reply = result.reply_text;
  if (result.question) {
    try { reply = await askModel(result.question, config.modelKey); }
    catch { reply = 'โมเดลยังไม่พร้อม กรุณาลองใหม่ภายหลัง'; }
  }
  if (result.dispatch) {
    const sent = await backend({ op: 'dispatch', request_id: result.request_id }, 70_000);
    const detail = sent.worktree ? `\nWorktree: ${sent.worktree}` : '';
    reply = `คำขอ ${result.request_id}: ${sent.status}${detail}`;
  }
  if (reply) await sendText(client, config.owner, reply);
}

let drainQueue = Promise.resolve();

function drainOutbox(owner, client, backendFn = chiefBackend, limit = 20) {
  const run = drainQueue.then(async () => {
    for (let sent = 0; sent < limit; sent += 1) {
      const { message } = await backendFn({ op: 'next_outbox' });
      if (!message) return;
      await sendText(client, owner, message.text, message.uuid);
      await backendFn({ op: 'ack_outbox', uuid: message.uuid });
    }
  });
  drainQueue = run.catch(() => {});
  return run;
}

async function chiefCycle(owner, client, backendFn = chiefBackend) {
  await backendFn({ op: 'tick' }, 15_000);
  await drainOutbox(owner, client, backendFn);
}

async function assertCutover(backendFn = chiefBackend) {
  const check = await backendFn({ op: 'cutover_check' }, 15_000);
  if (!check.ok) {
    throw new Error(`Cutover refused: legacy requests in flight ${JSON.stringify(check.in_flight)}${check.error ? ` (${check.error})` : ''}`);
  }
}

async function handleChiefEvent(event, config, client, { backendFn = chiefBackend, fetchImpl = fetch } = {}) {
  const request = parseTrustedMessage(event, { allowedOpenId: config.owner });
  if (request.action === 'ignore') return;
  const text = JSON.parse(event.message.content).text.trim();
  const result = await backendFn({ op: 'process', sender_open_id: request.sender_open_id,
    message_id: request.message_id, text });
  if (result.duplicate) return;
  if (result.question) {
    let reply;
    try { reply = await askModel(result.question, config.modelKey, fetchImpl); }
    catch { reply = 'โมเดลยังไม่พร้อม กรุณาลองใหม่ภายหลัง'; }
    await sendText(client, config.owner, reply, `Q-${request.message_id.slice(-40)}`);
  }
  await drainOutbox(config.owner, client, backendFn);
}

const RUNTIMES = {
  legacy: {
    cycle: (owner, client) => deliverCompletion(owner, client),
    handle: handleEvent,
    failure: 'Lark completion check failed; inspect local queue status',
  },
  chief: {
    cycle: (owner, client) => chiefCycle(owner, client),
    handle: handleChiefEvent,
    failure: 'Chief outbox cycle failed; inspect local queue status',
  },
};

function main() {
  const runtime = process.env.LARK_DISPATCH_RUNTIME || 'legacy';
  if (!Object.hasOwn(RUNTIMES, runtime)) throw new Error('LARK_DISPATCH_RUNTIME must be legacy or chief');
  const owner = process.env.LARK_DISPATCH_ALLOWED_OPEN_ID;
  if (!owner || !owner.startsWith('ou_') || owner === 'ou_REPLACE_WITH_YOUR_OPEN_ID') {
    throw new Error('Configure LARK_DISPATCH_ALLOWED_OPEN_ID');
  }
  const secrets = readSecrets(process.env.LARK_DISPATCH_DIRECT_SECRETS_FILE);
  if (runtime === 'chief') {
    assertCutover().then(() => start(owner, secrets, RUNTIMES.chief), error => {
      console.error(error.message);
      process.exit(1);
    });
    return;
  }
  start(owner, secrets, RUNTIMES.legacy);
}

function start(owner, secrets, runtime) {
  const Lark = require('@larksuiteoapi/node-sdk');
  const app = { appId: secrets.LARK_APP_ID, appSecret: secrets.LARK_APP_SECRET,
    domain: Lark.Domain.Lark, loggerLevel: Lark.LoggerLevel.error };
  const client = new Lark.Client(app);
  let watchdog;
  let ws;
  let completionTimer;
  let checkingCompletions = false;
  const clearWatchdog = () => { if (watchdog) clearTimeout(watchdog); watchdog = undefined; };
  const stopCompletions = () => {
    if (completionTimer) clearInterval(completionTimer);
    completionTimer = undefined;
  };
  const checkCompletions = async () => {
    if (checkingCompletions || ws.getConnectionStatus().state !== 'connected') return;
    checkingCompletions = true;
    try {
      await runtime.cycle(owner, client);
    } catch {
      console.error(runtime.failure);
    } finally {
      checkingCompletions = false;
    }
  };
  const onReady = () => {
    clearWatchdog();
    if (!completionTimer) completionTimer = setInterval(() => { void checkCompletions(); }, 60_000);
    void checkCompletions();
  };
  const armWatchdog = () => {
    clearWatchdog();
    watchdog = setTimeout(() => {
      if (ws.getConnectionStatus().state !== 'connected') {
        console.error('Lark connection did not recover within five minutes');
        stopCompletions();
        ws.close({ force: true });
        process.exitCode = 1;
      }
    }, 5 * 60_000);
  };
  ws = new Lark.WSClient({ ...app, handshakeTimeoutMs: 10_000,
    onReady, onReconnected: onReady, onReconnecting: armWatchdog,
    onError: () => { clearWatchdog(); stopCompletions(); ws.close({ force: true }); process.exitCode = 1; },
  });
  const config = { owner, modelKey: secrets.LITELLM_API_KEY };
  armWatchdog();
  Promise.resolve(ws.start({ eventDispatcher: new Lark.EventDispatcher({}).register({
    'im.message.receive_v1': async event => {
      // Return promptly: the SDK requires event acknowledgement within three seconds.
      void runtime.handle(event, config, client).catch(() => {
        console.error('Lark event handling failed; inspect local queue status');
      });
    },
  }) })).catch(() => { stopCompletions(); console.error('Lark connection failed'); process.exitCode = 1; });
  console.log('Lark dispatch direct bot started');
}

if (require.main === module) main();
module.exports = { CHAT_URL, MODEL, readSecrets, askModel, handleEvent, deliverCompletion,
  handleChiefEvent, drainOutbox, chiefCycle, assertCutover };
