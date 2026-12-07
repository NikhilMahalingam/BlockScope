import assert from 'node:assert/strict';
import test from 'node:test';
import { draftReport, readReport } from './reports.js';

test('a report request sends only event evidence and parses structured output', async (t) => {
  const expected = { summary: 'The classifier flagged a siren.',
    verification: 'Check existing site notifications.', suggested_response: '' };
  t.mock.method(globalThis, 'fetch', (url, options) => {
    assert.equal(url, 'https://api.openai.com/v1/responses');
    const body = JSON.parse(options.body);
    assert.deepEqual(JSON.parse(body.input), {
      source: 'acoustic', label: 'siren', detected_at: null, evidence: { model_score: .9 },
    });
    assert.equal(body.store, false);
    assert.equal(body.text.format.strict, true);
    return Response.json({ output: [{ content: [{ type: 'output_text', text: JSON.stringify(expected) }] }] });
  });
  assert.deepEqual(await draftReport({
    source: 'acoustic', label: 'siren', detected_at: null, evidence: { model_score: .9 }, device_id: 'pi_001',
  }, { apiKey: 'test-key', model: 'test-model', signal: new AbortController().signal }), expected);
  assert.equal(readReport({ ...expected, suggested_response: null }), null);
});
