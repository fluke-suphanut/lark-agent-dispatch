'use strict';

const crypto = require('node:crypto');
const { readSecrets } = require('./direct_bot');

function extractOwnerOpenId(event, challenge) {
  const message = event?.message;
  const openId = event?.sender?.sender_id?.open_id;
  if (message?.chat_type !== 'p2p' || message.message_type !== 'text' ||
      typeof openId !== 'string' || !/^ou_[A-Za-z0-9_-]+$/.test(openId)) return null;
  let content;
  try { content = JSON.parse(message.content).text; }
  catch { return null; }
  return content === `ผูก ${challenge}` ? openId : null;
}

function main() {
  const secrets = readSecrets(process.env.LARK_DISPATCH_DIRECT_SECRETS_FILE,
    { requireModelKey: false });
  const Lark = require('@larksuiteoapi/node-sdk');
  const app = { appId: secrets.LARK_APP_ID, appSecret: secrets.LARK_APP_SECRET,
    domain: Lark.Domain.Lark, loggerLevel: Lark.LoggerLevel.error };
  const challenge = crypto.randomBytes(6).toString('hex');
  const ws = new Lark.WSClient({ ...app, handshakeTimeoutMs: 10_000 });
  let finished = false;
  const finish = (code) => {
    if (finished) return;
    finished = true;
    clearTimeout(timeout);
    ws.close({ force: true });
    process.exitCode = code;
  };
  const timeout = setTimeout(() => {
    console.error('Owner enrollment timed out after five minutes');
    finish(1);
  }, 5 * 60_000);
  console.log(`ส่งข้อความ DM ถึงบอตว่า: ผูก ${challenge}`);
  Promise.resolve(ws.start({ eventDispatcher: new Lark.EventDispatcher({}).register({
    'im.message.receive_v1': async event => {
      const openId = extractOwnerOpenId(event, challenge);
      if (!openId) return;
      console.log(`LARK_DISPATCH_ALLOWED_OPEN_ID=${openId}`);
      finish(0);
    },
  }) })).catch(() => {
    console.error('Lark owner enrollment connection failed');
    finish(1);
  });
}

if (require.main === module) main();
module.exports = { extractOwnerOpenId };
