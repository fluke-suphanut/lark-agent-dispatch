// Generates an importable, inactive n8n workflow. No credential values are stored here.
const fs = require('node:fs');
const path = require('node:path');

const parser = fs.readFileSync(path.join(__dirname, 'parse_lark_event.js'), 'utf8')
  .replace(/if \(typeof module !== 'undefined'\)[^\n]*\n?/, '');
const tableId = 'CONFIGURE_DATA_TABLE_ID';
const table = { __rl: true, value: tableId, mode: 'list', cachedResultName: 'LarkDispatchRequests' };
const nodes = [];
const connections = {};
let counter = 0;
function add(name, type, typeVersion, parameters, x, y, extra = {}) {
  nodes.push({ id: `lark-dispatch-${++counter}`, name, type: `n8n-nodes-base.${type}`, typeVersion, position: [x, y], parameters, ...extra });
}
function link(from, to, index = 0) {
  const outs = (connections[from] ||= { main: [] }).main;
  while (outs.length <= index) outs.push([]);
  outs[index].push({ node: to, type: 'main', index: 0 });
}
function rule(value) {
  return { conditions: { options: { caseSensitive: true, leftValue: '', typeValidation: 'strict' }, conditions: [{ leftValue: '={{ $json.action }}', rightValue: value, operator: { type: 'string', operation: 'equals' } }], combinator: 'and' }, renameOutput: true, outputKey: value };
}
function filter(keyName, keyValue) { return { keyName, condition: 'eq', keyValue }; }
function dt(operation, filters = [], value = {}) {
  const p = { resource: 'row', operation, dataTableId: table };
  if (filters.length) { p.matchType = 'allConditions'; p.filters = { conditions: filters }; }
  if (operation === 'insert' || operation === 'update') p.columns = { mappingMode: 'defineBelow', value };
  if (operation === 'get') { p.returnAll = false; p.limit = 1; }
  return p;
}
const req = "$('Parse Lark event').first().json";
const reqFilter = filter('request_id', `={{ ${req}.request_id }}`);

add('Lark webhook', 'webhook', 2, { httpMethod: 'POST', path: 'lark-dispatch-personal', responseMode: 'responseNode', options: {} }, -820, 0, { webhookId: 'lark-dispatch-personal' });
add('Parse Lark event', 'code', 2, { mode: 'runOnceForEachItem', jsCode: `${parser}\nconst settings = { verificationToken: 'CONFIGURE_LARK_VERIFICATION_TOKEN', appId: 'CONFIGURE_LARK_APP_ID', allowedOpenId: 'CONFIGURE_OWNER_OPEN_ID' };\nreturn { json: parseLarkEvent($json, settings) };` }, -600, 0);
add('Acknowledge Lark', 'respondToWebhook', 1.1, { respondWith: 'json', responseBody: '={{ JSON.stringify($json.response || {}) }}', options: { responseCode: '={{ $json.httpStatus || 200 }}' } }, -380, -100);
add('Route command', 'switch', 3, { rules: { values: ['new', 'approve', 'decline', 'status', 'chat', 'help'].map(rule) }, options: {} }, -160, 0);
add('Only new request IDs', 'dataTable', 1.1, dt('rowNotExists', [filter('request_id', '={{ $json.request_id }}')]), 80, -600);
add('Queue request for review', 'dataTable', 1.1, dt('insert', [], Object.fromEntries(['request_id', 'status', 'sender_open_id', 'repo', 'kind', 'task_text'].map(k => [k, `={{ $json.${k} }}`]))), 300, -600);
add('Approve reviewed request', 'dataTable', 1.1, dt('update', [reqFilter, filter('status', 'pending_review'), filter('sender_open_id', `={{ ${req}.sender_open_id }}`)], { status: 'approved', approved_by: `={{ ${req}.approved_by }}`, approved_at: `={{ ${req}.approved_at }}` }), 80, -360);
add('Decline request', 'dataTable', 1.1, dt('update', [reqFilter, filter('status', 'pending_review'), filter('sender_open_id', `={{ ${req}.sender_open_id }}`)], { status: 'declined' }), 80, -120);
add('Read request status', 'dataTable', 1.1, dt('get', [reqFilter, filter('sender_open_id', `={{ ${req}.sender_open_id }}`)]), 80, 120);
add('Ask LLM', 'httpRequest', 4.2, { method: 'POST', url: 'http://llm-gateway.example.invalid/v1/chat/completions', authentication: 'genericCredentialType', genericAuthType: 'httpBearerAuth', sendBody: true, specifyBody: 'json', jsonBody: "={{ JSON.stringify({model: 'CONFIGURE_MODEL', temperature: 0.2, max_tokens: 700, messages: [{role: 'system', content: 'คุณเป็นผู้ช่วยงานส่วนตัว ตอบกระชับเป็นภาษาไทย ห้ามอ้างว่าทำงานใน Orca แล้วถ้าไม่มีผลจริง ห้ามเปิดเผย secrets หรือข้อมูลที่ไม่ได้ให้ในคำถาม'}, {role: 'user', content: $('Parse Lark event').first().json.question}]}) }}", options: { timeout: 30000 } }, 80, 360, { credentials: { httpBearerAuth: { id: 'CONFIGURE_LLM_BEARER_CREDENTIAL', name: 'LLM gateway key' } } });
add('Prepare Lark reply', 'code', 2, { mode: 'runOnceForEachItem', jsCode: `const request = ${req};\nlet reply = request.reply_text || '';\nif (request.action === 'status') reply = 'คำขอ ' + request.request_id + ': ' + ($json.status || 'ไม่พบ');\nif (request.action === 'chat') reply = String($json.choices?.[0]?.message?.content || 'โมเดลยังไม่ส่งคำตอบ').slice(0, 1500);\nreturn { json: { receiver: request.sender_open_id, reply_text: reply } };` }, 520, 0);
add('Get Lark app token', 'httpRequest', 4.2, { method: 'POST', url: 'https://open.larksuite.com/open-apis/auth/v3/tenant_access_token/internal', authentication: 'genericCredentialType', genericAuthType: 'httpCustomAuth', sendBody: true, specifyBody: 'json', jsonBody: '{}', options: { timeout: 10000 } }, 740, 0, { credentials: { httpCustomAuth: { id: 'CONFIGURE_LARK_APP_CREDENTIAL', name: 'Lark app ID and secret' } } });
add('Check Lark token', 'code', 2, { mode: 'runOnceForEachItem', jsCode: "if ($json.code !== 0 || typeof $json.tenant_access_token !== 'string' || !$json.tenant_access_token) throw new Error('Lark token request failed'); return { json: $json };" }, 940, 0);
add('Send Lark DM', 'httpRequest', 4.2, { method: 'POST', url: 'https://open.larksuite.com/open-apis/im/v1/messages?receive_id_type=open_id', sendHeaders: true, headerParameters: { parameters: [{ name: 'Authorization', value: "={{ 'Bearer ' + $json.tenant_access_token }}" }, { name: 'Content-Type', value: 'application/json; charset=utf-8' }] }, sendBody: true, specifyBody: 'json', jsonBody: "={{ JSON.stringify({ receive_id: $('Prepare Lark reply').first().json.receiver, msg_type: 'text', content: JSON.stringify({ text: $('Prepare Lark reply').first().json.reply_text }) }) }}", options: { timeout: 10000 } }, 1160, 0);
add('Check Lark delivery', 'code', 2, { mode: 'runOnceForEachItem', jsCode: "if ($json.code !== 0) throw new Error('Lark message delivery failed'); return { json: { delivered: true } };" }, 1380, 0);

link('Lark webhook', 'Parse Lark event');
link('Parse Lark event', 'Acknowledge Lark');
link('Acknowledge Lark', 'Route command');
link('Route command', 'Only new request IDs', 0);
link('Only new request IDs', 'Queue request for review');
link('Queue request for review', 'Prepare Lark reply');
link('Route command', 'Approve reviewed request', 1);
link('Approve reviewed request', 'Prepare Lark reply');
link('Route command', 'Decline request', 2);
link('Decline request', 'Prepare Lark reply');
link('Route command', 'Read request status', 3);
link('Read request status', 'Prepare Lark reply');
link('Route command', 'Ask LLM', 4);
link('Ask LLM', 'Prepare Lark reply');
link('Route command', 'Prepare Lark reply', 5);
link('Prepare Lark reply', 'Get Lark app token');
link('Get Lark app token', 'Check Lark token');
link('Check Lark token', 'Send Lark DM');
link('Send Lark DM', 'Check Lark delivery');

const workflow = { name: 'Lark dispatch Personal Bot (draft)', nodes, connections, active: false, settings: { executionOrder: 'v1', saveDataSuccessExecution: 'none' }, pinData: {}, tags: [] };
fs.writeFileSync(path.join(__dirname, 'lark_dispatch_workflow.json'), JSON.stringify(workflow, null, 2) + '\n');
