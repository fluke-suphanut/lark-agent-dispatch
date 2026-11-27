function parseLarkEvent(webhook, settings) {
  const body = webhook && typeof webhook.body === 'object' ? webhook.body : {};
  const header = body.header || {};
  const expectedToken = String(settings.verificationToken || '');
  const receivedToken = String(header.token || body.token || '');
  const ignored = (reason) => ({ action: 'ignore', reason, httpStatus: 200, response: {} });

  if (!expectedToken || !receivedToken || receivedToken !== expectedToken) {
    return { action: 'reject', reason: 'invalid_token', httpStatus: 403, response: {} };
  }
  if (body.type === 'url_verification') {
    const challenge = body.challenge;
    if (typeof challenge !== 'string' || !challenge) {
      return { action: 'reject', reason: 'invalid_challenge', httpStatus: 400, response: {} };
    }
    return { action: 'challenge', httpStatus: 200, response: { challenge } };
  }
  if (header.app_id !== settings.appId || header.event_type !== 'im.message.receive_v1') {
    return ignored('unrelated_event');
  }

  return parseTrustedMessage(body.event, settings, header.event_id || '');
}

// Call this only with an event authenticated by Lark's WebSocket SDK.
function parseTrustedMessage(input, settings, eventId = '') {
  const event = input || {};
  const message = event.message || {};
  const sender = event.sender?.sender_id?.open_id;
  const ignored = (reason) => ({ action: 'ignore', reason, httpStatus: 200, response: {} });
  if (sender !== settings.allowedOpenId || message.chat_type !== 'p2p') {
    return ignored('unauthorized_sender_or_chat');
  }
  if (message.message_type !== 'text' || !/^om_[A-Za-z0-9_-]{6,96}$/.test(message.message_id || '')) {
    return ignored('unsupported_message');
  }
  let content;
  try {
    content = JSON.parse(message.content || '{}').text;
  } catch {
    return ignored('invalid_content');
  }
  if (typeof content !== 'string' || content.length > 2300) {
    return ignored('invalid_text');
  }
  const text = content.trim();
  const base = {
    httpStatus: 200,
    response: {},
    sender_open_id: sender,
    message_id: message.message_id,
    event_id: eventId,
  };

  const newTask = text.match(/^งาน\s+(web-app|infra-config|team-notes|api-service|data-pipeline)\s+(inspect|draft)\s+([\s\S]+)$/i);
  if (newTask) {
    const task = newTask[3].trim();
    if (!task || task.length > 2000) {
      return { ...base, action: 'help', reply_text: 'คำขอยาวเกิน 2,000 ตัวอักษร' };
    }
    return {
      ...base,
      action: 'new',
      request_id: message.message_id,
      repo: newTask[1].toLowerCase(),
      kind: newTask[2].toLowerCase(),
      task_text: task,
      status: 'pending_review',
      reply_text: `คำขอ ${message.message_id} รอตรวจ: ${newTask[1]} / ${newTask[2]}\nส่ง “ยืนยัน ${message.message_id}” เพื่อเริ่ม หรือ “ปฏิเสธ ${message.message_id}”`,
    };
  }

  const decision = text.match(/^(ยืนยัน|ปฏิเสธ|สถานะ)\s+(om_[A-Za-z0-9_-]{6,96})$/);
  if (decision) {
    const action = { ยืนยัน: 'approve', ปฏิเสธ: 'decline', สถานะ: 'status' }[decision[1]];
    return {
      ...base,
      action,
      request_id: decision[2],
      approved_by: action === 'approve' ? sender : '',
      approved_at: action === 'approve' ? new Date().toISOString() : '',
      reply_text: action === 'approve' ? `อนุมัติคำขอ ${decision[2]} แล้ว` : action === 'decline' ? `ปฏิเสธคำขอ ${decision[2]} แล้ว` : '',
    };
  }
  const chat = text.match(/^ถาม\s+([\s\S]+)$/);
  if (chat && chat[1].trim()) {
    return { ...base, action: 'chat', question: chat[1].trim() };
  }
  return { ...base, action: 'help', reply_text: 'รูปแบบ: ถาม <คำถาม> · งาน <repo> <inspect|draft> <คำสั่ง> · ยืนยัน <รหัส> · ปฏิเสธ <รหัส> · สถานะ <รหัส>' };
}

if (typeof module !== 'undefined') module.exports = { parseLarkEvent, parseTrustedMessage };
