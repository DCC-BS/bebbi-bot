// Runs the WAF report part of image/static/loader.js against a stubbed fetch (started by test_loader_waf_report.py).
// Usage: node loader_waf_report.mjs <path to loader.js>
import fs from 'node:fs';
import assert from 'node:assert/strict';

const src = fs.readFileSync(process.argv[2], 'utf8');
const part = src.slice(src.indexOf('// Reports of requests the Airlock WAF blocked'));
assert.ok(part.length > 500);

// The end of Airlock's error page as it is served (HTTP 400, text/html).
const blockPage = (id) => `<!DOCTYPE html>
<html xml:lang="de" lang="de" class="no-js">
<head><base href="/error_path/"><title>400 Bad Request</title></head>
<body id="error404" class="col">
					<h2>Statuscode 400</h2>
					<div class="text-section">
                    	<p>The server detected a syntax error in your request.<br/>Check your request and all parameters.</p>
						<p>-------------------------------</p>
						<p>

						Your request ID was: ${id}

                        </p>
					</div>
</body>
</html>`;

const REPORT_ROUTE = '/api/v1/dcc/waf-report';
const calls = []; // what the native fetch saw
let reportStatus = 204;
const answers = {}; // url -> {status, type, body}
const nativeFetch = async (input, init) => {
	const url = typeof input === 'string' ? input : (input.url ?? String(input));
	calls.push({ url, init });
	if (url === REPORT_ROUTE) return { ok: reportStatus < 300, status: reportStatus };
	if (url.includes('network-error')) throw new TypeError('Failed to fetch');
	const a = answers[url] ?? { status: 200, type: 'application/json', body: '{}' };
	const response = new Response(a.body ?? '', { status: a.status, headers: { 'content-type': a.type } });
	response.marker = 'original';
	return response;
};
const g = globalThis;
g.location = new URL('https://chat.example/c/1');
g.localStorage = { token: 'tok' };
const load = () => {
	g.window = { fetch: nativeFetch };
	new Function(part)();
	return g.window.fetch;
};
const reports = () => calls.filter((c) => c.url === REPORT_ROUTE).map((c) => JSON.parse(c.init.body));
const tick = () => new Promise((resolve) => setTimeout(resolve, 10));
const id = '1146a8db-6adb-431e-8d81-c3e0b7a6ace0';
const html = 'text/html; charset=UTF-8';

let f = load();
answers[`/api/v1/chats/${id}/view`] = { status: 400, type: html, body: blockPage('axk1ZqfnAfsuJkGljRGObwAAANY') };
const upload = String(new URL('/api/v1/files/?process=true', g.location));
answers[upload] = { status: 400, type: html, body: '<html>a 400 page without an id</html>' };
answers['/api/v1/own-400'] = { status: 400, type: 'application/json', body: '{"detail":"Bad Request"}' };
answers['/api/v1/gateway-413'] = { status: 413, type: 'text/plain', body: 'Payload Too Large' };
answers['/api/v1/html-403'] = { status: 403, type: html, body: blockPage('x'.repeat(27)) };
answers['https://other.example/api/x'] = { status: 400, type: html, body: blockPage('y'.repeat(27)) };
answers['/static/x.js'] = { status: 400, type: html, body: blockPage('z'.repeat(27)) };

// The caller gets the original response with an unread body, and rejections untouched.
const response = await f(`/api/v1/chats/${id}/view`, { method: 'post', body: '{"secret":1}' });
assert.equal(response.marker, 'original');
assert.equal(response.bodyUsed, false);
assert.match(await response.text(), /Your request ID was/);
await assert.rejects(f('/api/network-error'), TypeError);

await f(`/api/v1/chats/${id}/view`, { method: 'POST' }); // again within 5 minutes: not reported
await f(new URL(upload), { method: 'POST' });
for (const url of ['/api/v1/own-400', '/api/v1/gateway-413', '/api/v1/html-403', 'https://other.example/api/x', '/static/x.js', '/api/v1/ok'])
	await f(url);
await tick();
assert.deepEqual(reports(), [
	{ method: 'POST', path: '/api/v1/chats/{id}/view', requestId: 'axk1ZqfnAfsuJkGljRGObwAAANY' },
	{ method: 'POST', path: '/api/v1/files/', requestId: '' },
]);
const sentInit = calls.find((c) => c.url === REPORT_ROUTE).init;
assert.equal(sentInit.headers.Authorization, 'Bearer tok');
assert.ok(!sentInit.body.includes('secret') && !sentInit.body.includes(id));

// At most 20 reports per page load.
for (let i = 0; i < 40; i++) {
	answers[`/api/v1/n${i}`] = { status: 400, type: html, body: blockPage(`id${i}`.padEnd(27, 'A')) };
	await f(`/api/v1/n${i}`);
}
await tick();
assert.equal(reports().length, 20);
console.log('reporter ok');

// A refused report switches the reporter off.
calls.length = 0;
reportStatus = 404;
f = load();
answers['/api/v1/a'] = answers['/api/v1/b'] = { status: 400, type: html, body: blockPage('b'.repeat(27)) };
await f('/api/v1/a');
await tick();
await f('/api/v1/b');
await tick();
assert.equal(reports().length, 1);
console.log('switch-off ok');
