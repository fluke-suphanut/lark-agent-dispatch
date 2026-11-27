const test = require('node:test');
const assert = require('node:assert/strict');
const { parseLarkEvent, parseTrustedMessage } = require('../n8n/parse_lark_event');

const settings = { verificationToken: 'fixture-token', appId: 'cli_fixture', allowedOpenId: 'ou_owner' };
function event(text, openId = 'ou_owner') {
  return { body: {
    header: { token: 'fixture-token', app_id: 'cli_fixture', event_type: 'im.message.receive_v1', event_id: 'ev_fixture' },
    event: { sender: { sender_id: { open_id: openId } }, message: {
      message_id: 'om_1234567890', message_type: 'text', chat_type: 'p2p', content: JSON.stringify({ text }),
    } },
  } };
}

test('accepts Lark challenge only with token', () => {
  const valid = parseLarkEvent({ body: { type: 'url_verification', token: 'fixture-token', challenge: 'abc' } }, settings);
  assert.deepEqual(valid.response, { challenge: 'abc' });
  assert.equal(parseLarkEvent({ body: { type: 'url_verification', token: 'wrong', challenge: 'abc' } }, settings).httpStatus, 403);
});

test('creates a reviewed request and parses approval', () => {
  const created = parseLarkEvent(event('งาน team-notes draft สรุปเอกสาร'), settings);
  assert.equal(created.action, 'new');
  assert.equal(created.status, 'pending_review');
  assert.equal(created.repo, 'team-notes');
  const approved = parseLarkEvent(event('ยืนยัน om_1234567890'), settings);
  assert.equal(approved.action, 'approve');
  assert.equal(approved.approved_by, 'ou_owner');
});

test('ignores another user or a group chat', () => {
  assert.equal(parseLarkEvent(event('งาน team-notes draft test', 'ou_other'), settings).action, 'ignore');
  const group = event('งาน team-notes draft test');
  group.body.event.message.chat_type = 'group';
  assert.equal(parseLarkEvent(group, settings).action, 'ignore');
});

test('does not turn unknown commands into tasks', () => {
  assert.equal(parseLarkEvent(event('sudo deploy production'), settings).action, 'help');
  assert.equal(parseLarkEvent(event('ถาม สรุปงานวันนี้'), settings).action, 'chat');
});

test('trusted WebSocket event still requires the configured owner and private DM', () => {
  assert.equal(parseTrustedMessage(event('ถาม ทดสอบ').body.event, settings).action, 'chat');
  assert.equal(parseTrustedMessage(event('ถาม ทดสอบ', 'ou_other').body.event, settings).action, 'ignore');
  const group = event('ถาม ทดสอบ').body.event;
  group.message.chat_type = 'group';
  assert.equal(parseTrustedMessage(group, settings).action, 'ignore');
});
