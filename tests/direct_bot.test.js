const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { readSecrets, askModel, deliverCompletion, handleChiefEvent, drainOutbox, chiefCycle, assertCutover,
  CHAT_URL, MODEL } = require('../direct_bot');
const { extractOwnerOpenId } = require('../owner_enroll');

test('reads a mode-600 bot secret file and rejects broad file permissions', () => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'lark-dispatch-test-'));
  const file = path.join(directory, 'bot.env');
  try {
    fs.writeFileSync(file, 'LARK_APP_ID=cli_fixture\nLARK_APP_SECRET=fixture\nLITELLM_API_KEY=sk-fixture\n');
    fs.chmodSync(file, 0o600);
    assert.equal(readSecrets(file).LITELLM_API_KEY, 'sk-fixture');
    fs.writeFileSync(file, 'LARK_APP_ID=cli_fixture\nLARK_APP_SECRET=fixture\nLITELLM_API_KEY=sk-generic-fixture\n');
    assert.equal(readSecrets(file).LITELLM_API_KEY, 'sk-generic-fixture');
    fs.writeFileSync(file, 'LARK_APP_ID=cli_fixture\nLARK_APP_SECRET = fixture\n');
    assert.equal(readSecrets(file, { requireModelKey: false }).LARK_APP_ID, 'cli_fixture');
    assert.throws(() => readSecrets(file), /Missing LITELLM_API_KEY/);
    fs.chmodSync(file, 0o644);
    assert.throws(() => readSecrets(file), /owner-only/);
  } finally {
    fs.rmSync(directory, { recursive: true, force: true });
  }
});

test('owner enrollment accepts only exact private challenge', () => {
  const event = { sender: { sender_id: { open_id: 'ou_owner' } }, message: {
    chat_type: 'p2p', message_type: 'text', content: JSON.stringify({ text: 'ผูก abc123' }),
  } };
  assert.equal(extractOwnerOpenId(event, 'abc123'), 'ou_owner');
  assert.equal(extractOwnerOpenId(event, 'wrong'), null);
  assert.equal(extractOwnerOpenId({ ...event, message: { ...event.message, chat_type: 'group' } }, 'abc123'), null);
});

test('chat uses the configured OpenAI-compatible endpoint and model', async () => {
  let called;
  const fakeFetch = async (url, options) => {
    called = { url, options };
    return { ok: true, json: async () => ({ choices: [{ message: { content: 'ตอบแล้ว' } }] }) };
  };
  assert.equal(await askModel('ทดสอบ', 'sk-fixture', fakeFetch), 'ตอบแล้ว');
  assert.equal(called.url, CHAT_URL);
  assert.ok(called.url.endsWith("/v1/chat/completions"));
  assert.equal(JSON.parse(called.options.body).model, MODEL);
  assert.equal(MODEL, process.env.LLM_MODEL || "local-model");
});

test('completion reply goes to owner before local acknowledgement', async () => {
  const calls = [];
  const backend = async payload => {
    calls.push(payload.op);
    if (payload.op === 'poll_completions') return { notification: { request_id: 'om_fixture123', reply_text: 'เสร็จแล้ว' } };
    return { acknowledged: true };
  };
  const client = { im: { v1: { message: { create: async message => {
    calls.push('send');
    assert.equal(message.data.receive_id, 'ou_owner');
    assert.equal(JSON.parse(message.data.content).text, 'เสร็จแล้ว');
    return { code: 0 };
  } } } } };
  await deliverCompletion('ou_owner', client, backend);
  assert.deepEqual(calls, ['poll_completions', 'send', 'ack_completion']);
});

test('failed Lark delivery does not acknowledge completion', async () => {
  const calls = [];
  const backend = async payload => {
    calls.push(payload.op);
    return { notification: { request_id: 'om_fixture123', reply_text: 'เสร็จแล้ว' } };
  };
  const client = { im: { v1: { message: { create: async () => ({ code: 500 }) } } } };
  await assert.rejects(deliverCompletion('ou_owner', client, backend), /Lark send failed/);
  assert.deepEqual(calls, ['poll_completions']);
});

function chiefEvent(text, { openId = 'ou_owner', chatType = 'p2p', messageId = 'om_1234567890' } = {}) {
  return { sender: { sender_id: { open_id: openId } }, message: {
    message_id: messageId, message_type: 'text', chat_type: chatType, content: JSON.stringify({ text }),
  } };
}

function recordingClient(sent, failWith) {
  return { im: { v1: { message: { create: async message => {
    if (failWith) return { code: failWith };
    sent.push({ to: message.data.receive_id, text: JSON.parse(message.data.content).text, data: message.data });
    return { code: 0 };
  } } } } };
}

function outboxBackend(messages, calls = []) {
  const queue = [...messages];
  return async payload => {
    calls.push(payload.op);
    if (payload.op === 'next_outbox') return { message: queue.shift() || null };
    if (payload.op === 'process') return { ok: true };
    return { acknowledged: true };
  };
}

test('chief mode sends the raw owner text to the chief backend and delivers the outbox with uuid', async () => {
  const payloads = [];
  const queue = [{ uuid: 'P1-r0-reply-1', text: 'รับงานแล้ว P1' }];
  const backendFn = async payload => {
    payloads.push(payload);
    if (payload.op === 'next_outbox') return { message: queue.shift() || null };
    return payload.op === 'process' ? { ok: true } : { acknowledged: true };
  };
  const sent = [];
  const raw = 'งาน api-service inspect ตรวจเอกสารสังเคราะห์';
  await handleChiefEvent(chiefEvent(`  ${raw} `), { owner: 'ou_owner', modelKey: 'sk-fixture' },
    recordingClient(sent), { backendFn });
  assert.deepEqual(payloads.map(item => item.op), ['process', 'next_outbox', 'ack_outbox', 'next_outbox']);
  assert.deepEqual(payloads[0], { op: 'process', sender_open_id: 'ou_owner', message_id: 'om_1234567890', text: raw });
  assert.deepEqual(payloads[2], { op: 'ack_outbox', uuid: 'P1-r0-reply-1' });
  assert.equal(sent.length, 1);
  assert.equal(sent[0].to, 'ou_owner');
  assert.equal(sent[0].data.uuid, 'P1-r0-reply-1');
  assert.equal(sent[0].text, 'รับงานแล้ว P1');
});

test('chief mode ignores other senders and group chats before any backend call', async () => {
  const calls = [];
  const backendFn = outboxBackend([], calls);
  const config = { owner: 'ou_owner', modelKey: 'sk-fixture' };
  await handleChiefEvent(chiefEvent('งาน ตรวจ', { openId: 'ou_other' }), config, recordingClient([]), { backendFn });
  await handleChiefEvent(chiefEvent('งาน ตรวจ', { chatType: 'group' }), config, recordingClient([]), { backendFn });
  assert.deepEqual(calls, []);
});

test('chief mode stops at a duplicate Lark event', async () => {
  const calls = [];
  const backendFn = async payload => { calls.push(payload.op); return { duplicate: true }; };
  await handleChiefEvent(chiefEvent('ยืนยัน P1-r1'), { owner: 'ou_owner', modelKey: 'sk-fixture' },
    recordingClient([]), { backendFn });
  assert.deepEqual(calls, ['process']);
});

test('chief mode answers a question through LiteLLM with a uuid derived from the message', async () => {
  const sent = [];
  const backendFn = async payload => (payload.op === 'process' ? { question: 'วันนี้วันอะไร' } : { message: null });
  const fetchImpl = async () => ({ ok: true, json: async () => ({ choices: [{ message: { content: 'วันพุธ' } }] }) });
  const config = { owner: 'ou_owner', modelKey: 'sk-fixture' };
  await handleChiefEvent(chiefEvent('ถาม วันนี้วันอะไร'), config, recordingClient(sent), { backendFn, fetchImpl });
  assert.equal(sent[0].text, 'วันพุธ');
  assert.equal(sent[0].data.uuid, 'Q-om_1234567890');
  const failing = async () => { throw new Error('down'); };
  await handleChiefEvent(chiefEvent('ถาม อีกครั้ง', { messageId: 'om_' + 'x'.repeat(96) }), config,
    recordingClient(sent), { backendFn, fetchImpl: failing });
  assert.match(sent[1].text, /โมเดลยังไม่พร้อม/);
  assert.ok(sent[1].data.uuid.length <= 50);
});

test('outbox message is not acknowledged when Lark delivery fails', async () => {
  const calls = [];
  const backendFn = outboxBackend([{ uuid: 'P1-r1-plan-1', text: 'แผน' }], calls);
  await assert.rejects(drainOutbox('ou_owner', recordingClient([], 500), backendFn), /Lark send failed/);
  assert.deepEqual(calls, ['next_outbox']);
});

test('concurrent outbox drains deliver each message once and in order', async () => {
  const sent = [];
  const queue = [{ uuid: 'P1-r0-reply-1', text: 'หนึ่ง' }, { uuid: 'P1-r1-plan-1', text: 'สอง' }];
  const backendFn = async payload => {
    await new Promise(resolve => setImmediate(resolve));
    return payload.op === 'next_outbox' ? { message: queue.shift() || null } : { acknowledged: true };
  };
  const client = recordingClient(sent);
  await Promise.all([drainOutbox('ou_owner', client, backendFn), drainOutbox('ou_owner', client, backendFn)]);
  assert.deepEqual(sent.map(item => item.text), ['หนึ่ง', 'สอง']);
});

test('chief interval runs the timers before delivering the outbox', async () => {
  const calls = [];
  await chiefCycle('ou_owner', recordingClient([]), outboxBackend([], calls));
  assert.deepEqual(calls, ['tick', 'next_outbox']);
});

test('cutover is refused while the legacy queue has a request in flight', async () => {
  await assert.rejects(assertCutover(async () => ({ ok: false, in_flight: { dispatched: 1 } })), /Cutover refused.*dispatched/);
  await assert.rejects(assertCutover(async () => ({ ok: false, in_flight: {}, error: 'legacy database unreadable: DatabaseError' })),
    /Cutover refused.*unreadable/);
  await assertCutover(async () => ({ ok: true, in_flight: {} }));
});

test('legacy completion message carries no uuid', async () => {
  const sent = [];
  const backendFn = async payload => (payload.op === 'poll_completions'
    ? { notification: { request_id: 'om_fixture123', reply_text: 'เสร็จแล้ว' } } : { acknowledged: true });
  await deliverCompletion('ou_owner', recordingClient(sent), backendFn);
  assert.equal('uuid' in sent[0].data, false);
});
