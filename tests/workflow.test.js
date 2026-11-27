const test = require('node:test');
const assert = require('node:assert/strict');
const workflow = require('../n8n/lark_dispatch_workflow.json');

test('workflow stays inactive until app, model, and credentials are configured', () => {
  assert.equal(workflow.active, false);
  const source = JSON.stringify(workflow);
  for (const placeholder of [
    'CONFIGURE_LARK_VERIFICATION_TOKEN',
    'CONFIGURE_LARK_APP_ID',
    'CONFIGURE_OWNER_OPEN_ID',
    'CONFIGURE_LLM_BEARER_CREDENTIAL',
    'CONFIGURE_LARK_APP_CREDENTIAL',
  ]) assert.ok(source.includes(placeholder), placeholder);
  const model = workflow.nodes.find(n => n.name === 'Ask LLM');
  assert.equal(model.parameters.url, 'http://llm-gateway.example.invalid/v1/chat/completions');
  assert.ok(model.parameters.jsonBody.includes("model: 'CONFIGURE_MODEL'"));
});

test('every user-facing branch replies only after review or model result', () => {
  const names = new Set(workflow.nodes.map(n => n.name));
  const next = (from, index = 0) => (workflow.connections[from]?.main[index] || []).map(c => c.node);
  assert.equal(names.size, workflow.nodes.length);
  assert.deepEqual(next('Acknowledge Lark'), ['Route command']);
  assert.deepEqual(next('Route command', 0), ['Only new request IDs']);
  assert.deepEqual(next('Only new request IDs'), ['Queue request for review']);
  assert.deepEqual(next('Route command', 1), ['Approve reviewed request']);
  assert.deepEqual(next('Route command', 2), ['Decline request']);
  assert.deepEqual(next('Route command', 3), ['Read request status']);
  assert.deepEqual(next('Route command', 4), ['Ask LLM']);
  assert.deepEqual(next('Route command', 5), ['Prepare Lark reply']);
  for (const name of ['Queue request for review', 'Approve reviewed request', 'Decline request', 'Read request status', 'Ask LLM']) {
    assert.deepEqual(next(name), ['Prepare Lark reply']);
  }
  assert.deepEqual(next('Check Lark delivery'), []);
});
