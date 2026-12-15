// Open WebUI loads /static/loader.js on every page (app.html). Upstream ships an empty one; image/Dockerfile copies
// this file over it. It holds four independent parts: download buttons for files in chats, the lines that load the
// feedback button, (at the end) reports of requests the Airlock WAF blocked, and the build tag badge.

// Download buttons for files in chats (docs/file-downloads.md).
//
// Open WebUI's file chip opens a preview, and the download link there is the file name, which
// users do not find. This script adds:
//   - a download button inside each file chip of an assistant message (files our tools attach to the reply), and
//   - a "Herunterladen" button in the header of the file preview.
// The URL comes from the file id in the chat data or in the preview's own link, never from model output.
// It reads Open WebUI's markup (selectors below); check them on every Open WebUI upgrade.
//
// The feedback button is its own file, kdkp/feedback.js (docs/feedback.md); the last lines here load it.
(() => {
	'use strict';

	const LABELS = { de: 'Herunterladen', en: 'Download', fr: 'Télécharger', it: 'Scarica' };
	// The preview's file link: /api/v1/files/<id>/content. Other previews (knowledge, URLs) get no button.
	const FILE_LINK = /^\/api\/v1\/files\/([0-9a-fA-F-]{36})\/content$/;
	const CHAT_PATH = /^\/c\/([0-9a-fA-F-]{36})$/;
	// A file chip of an assistant message: ResponseMessage.svelte → files row → FileItem.svelte.
	const CHIP = '.chat-assistant div.overflow-x-auto.flex-wrap > div > div.relative.group > button';
	const DONE = 'data-kdkp-download';
	const REFETCH_MS = 2000;
	const MAX_TRIES = 5;
	const misses = new WeakMap();

	const ICON =
		'<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" aria-hidden="true">' +
		'<path stroke-linecap="round" stroke-linejoin="round" d="M3 16.5v2.25A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75V16.5M16.5 12 12 16.5m0 0L7.5 12m4.5 4.5V3"/></svg>';

	const CSS = `
.kdkp-dl-chip{position:absolute;right:4px;top:50%;transform:translateY(-50%);width:24px;height:24px;display:flex;
	align-items:center;justify-content:center;border-radius:8px;color:#6b7280;transition:background-color .15s,color .15s}
.kdkp-dl-chip:hover,.kdkp-dl-chip:focus-visible{background:rgba(0,0,0,.07);color:#111827}
.dark .kdkp-dl-chip{color:#9ca3af}
.dark .kdkp-dl-chip:hover,.dark .kdkp-dl-chip:focus-visible{background:rgba(255,255,255,.1);color:#f3f4f6}
.kdkp-dl-chip svg{width:15px;height:15px}
.kdkp-dl-chip-btn{padding-right:2.125rem}
.kdkp-dl-modal{display:inline-flex;align-items:center;gap:6px;padding:5px 12px;border-radius:9999px;font-size:13px;
	line-height:18px;font-weight:500;white-space:nowrap;background:#000;color:#fff;transition:background-color .15s}
.kdkp-dl-modal:hover,.kdkp-dl-modal:focus-visible{background:#1f2937}
.dark .kdkp-dl-modal{background:#fff;color:#000}
.dark .kdkp-dl-modal:hover,.dark .kdkp-dl-modal:focus-visible{background:#e5e7eb}
.kdkp-dl-modal svg{width:15px;height:15px}
.kdkp-dl-modal-actions{display:flex;align-items:center;gap:10px}`;

	const label = () => {
		const lang = document.documentElement.lang || localStorage.getItem('locale') || navigator.language || 'de';
		return LABELS[lang.toLowerCase().split('-')[0]] || LABELS.en;
	};

	const downloadUrl = (fileId) => `/api/v1/files/${encodeURIComponent(fileId)}/content?attachment=true`;

	const link = (className, name) => {
		const a = document.createElement('a');
		a.className = className;
		a.setAttribute('download', name || '');
		a.title = label();
		a.setAttribute('aria-label', name ? `${label()}: ${name}` : label());
		return a;
	};

	// Files of the open chat per message, in the order Open WebUI shows them (images and files).
	let chat = { id: null, at: 0, request: null };

	const fetchChat = (chatId) => {
		const headers = localStorage.token ? { Authorization: `Bearer ${localStorage.token}` } : {};
		return fetch(`/api/v1/chats/${chatId}`, { headers, credentials: 'same-origin' })
			.then((response) => {
				if (!response.ok) {
					if (chat.id === chatId) chat.at = 0;
					return null;
				}
				return response.json();
			})
			.then((data) => {
				const files = {};
				const messages = data?.chat?.history?.messages || {};
				for (const [id, message] of Object.entries(messages)) {
					files[id] = (message?.files || []).filter((f) => f && ['image', 'file'].includes(f.type));
				}
				return files;
			})
			.catch(() => {
				if (chat.id === chatId) chat.at = 0;
				return {};
			});
	};

	const chatFiles = (chatId, fresh) => {
		const now = Date.now();
		if (chat.id !== chatId || (fresh && now - chat.at > REFETCH_MS)) {
			chat = { id: chatId, at: now, request: fetchChat(chatId) };
		}
		return chat.request;
	};

	// The chip at this position must be the file of that name; otherwise no button (never a wrong file).
	const fileOf = (files, messageId, index, name) => {
		const file = files?.[messageId]?.[index];
		return file && file.type === 'file' && file.id && file.name === name ? file : null;
	};

	const addChipButton = async (button, chatId) => {
		const wrapper = button.parentElement;
		const cell = wrapper.parentElement;
		const message = button.closest('[id^="message-"]');
		const name = button.querySelector('.truncate')?.textContent?.trim() ?? '';
		if (!message || !cell?.parentElement) return;
		wrapper.setAttribute(DONE, 'pending');
		const messageId = message.id.slice('message-'.length);
		const index = Array.prototype.indexOf.call(cell.parentElement.children, cell);

		// A file attached while the answer streams is not in the cached chat yet: fetch again (throttled).
		let file = fileOf(await chatFiles(chatId, false), messageId, index, name);
		if (!file) file = fileOf(await chatFiles(chatId, true), messageId, index, name);
		if (!file || !wrapper.isConnected) {
			// Not saved yet (or not ours): look again after the refetch pause, a few times at most.
			wrapper.removeAttribute(DONE);
			const tries = (misses.get(wrapper) || 0) + 1;
			misses.set(wrapper, tries);
			if (file === null && tries < MAX_TRIES) setTimeout(schedule, REFETCH_MS + 100);
			else wrapper.setAttribute(DONE, 'none');
			return;
		}
		const a = link('kdkp-dl-chip', file.name);
		a.href = downloadUrl(file.id);
		a.innerHTML = ICON;
		button.classList.add('kdkp-dl-chip-btn');
		wrapper.appendChild(a);
		wrapper.setAttribute(DONE, 'done');
	};

	const addModalButton = (dialog) => {
		const header = dialog.querySelector('.pb-2 > .flex.items-start.justify-between');
		const fileLink = header?.querySelector('a[href]');
		const match = fileLink?.getAttribute('href')?.match(FILE_LINK);
		const actions = header?.lastElementChild;
		if (!match || !actions || actions.contains(fileLink)) return;
		const existing = actions.querySelector('.kdkp-dl-modal');
		if (existing?.dataset.fileId === match[1]) return;
		existing?.remove();
		const a = link('kdkp-dl-modal', fileLink.textContent.trim());
		a.href = downloadUrl(match[1]);
		a.dataset.fileId = match[1];
		a.innerHTML = ICON;
		a.append(label());
		actions.classList.add('kdkp-dl-modal-actions');
		actions.prepend(a);
	};

	const scan = () => {
		try {
			for (const dialog of document.querySelectorAll('[role="dialog"]')) addModalButton(dialog);
			const chatId = location.pathname.match(CHAT_PATH)?.[1];
			if (!chatId) return;
			for (const button of document.querySelectorAll(CHIP)) {
				if (!button.parentElement.hasAttribute(DONE)) addChipButton(button, chatId);
			}
		} catch (error) {
			console.debug('[kdkp] download buttons:', error);
		}
	};

	let queued = false;
	const schedule = () => {
		if (queued) return;
		queued = true;
		setTimeout(() => {
			queued = false;
			scan();
		}, 150);
	};

	const isOwnElement = (node) =>
		node.nodeType === 1 && (node.classList.contains('kdkp-dl-chip') || node.classList.contains('kdkp-dl-modal'));

	const isRelevantNode = (node) => {
		if (node.nodeType !== 1 || isOwnElement(node)) return false;
		return Boolean(
			node.matches?.('.chat-assistant, [role="dialog"]') ||
				node.closest?.('.chat-assistant, [role="dialog"]') ||
				node.querySelector?.('.chat-assistant, [role="dialog"]'),
		);
	};

	let lastPath = location.pathname;
	const onMutations = (records) => {
		if (location.pathname !== lastPath) {
			lastPath = location.pathname;
			schedule();
			return;
		}
		for (const record of records) {
			if (record.target?.nodeType === 1 && record.target.closest?.('.chat-assistant, [role="dialog"]')) {
				if ([...record.addedNodes].some((node) => !isOwnElement(node))) {
					schedule();
					return;
				}
			}
			for (const node of record.addedNodes) {
				if (isRelevantNode(node)) {
					schedule();
					return;
				}
			}
		}
	};

	const start = () => {
		const style = document.createElement('style');
		style.textContent = CSS;
		document.head.appendChild(style);
		new MutationObserver(onMutations).observe(document.body, { childList: true, subtree: true });
		schedule();
	};

	if (document.body) start();
	else document.addEventListener('DOMContentLoaded', start);
})();

(() => {
	const script = document.createElement('script');
	script.src = '/static/kdkp/feedback.js';
	script.defer = true;
	document.head.appendChild(script);
})();

// Reports of requests the Airlock WAF blocked (docs/waf-reports.md).
//
// A request the WAF blocks never reaches Open WebUI, so none of our logs shows it. The browser sees the answer:
// always HTTP 400 with an HTML error page that ends in "Your request ID was: <id>". Open WebUI answers its own 400
// with JSON. A blocked API call is reported to waf_report.py (image/site-packages), which logs the method, the path
// without ids and Airlock's request id, the key the WAF team looks a block up by. Never a body or a query.
// The page's own call is passed through untouched: same promise, and the body is read from a copy.
(() => {
	'use strict';

	const REPORT_ROUTE = '/api/v1/dcc/waf-report';
	const API = /^\/(api|ollama|openai)\//;
	const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;
	const HTML_TYPE = /^text\/html\b/i;
	const REQUEST_ID = /Your request ID was:\s*([A-Za-z0-9@_-]{8,64})/;
	const MAX_PAGE = 50000; // characters of the error page searched for the id (the page is about 4000)
	const REPEAT_MS = 5 * 60 * 1000; // the same method and path again: at most once in this time
	const MAX_REPORTS = 20; // per page load

	const nativeFetch = window.fetch;
	if (typeof nativeFetch !== 'function') return;

	const sent = new Map();
	let count = 0;
	let off = false;

	const send = (report) => {
		const headers = { 'Content-Type': 'application/json' };
		try {
			if (localStorage.token) headers.Authorization = `Bearer ${localStorage.token}`;
		} catch {
			// no storage: the session cookie signs the report
		}
		nativeFetch(REPORT_ROUTE, {
			method: 'POST',
			headers,
			body: JSON.stringify(report),
			credentials: 'same-origin',
			keepalive: true,
		})
			.then((response) => {
				// Route switched off (DCC_ENABLE_WAF_REPORTS), signed out, or the report itself blocked: stop.
				if (!response.ok) off = true;
			})
			.catch(() => {});
	};

	const inspect = (input, init, response) => {
		if (off || count >= MAX_REPORTS || response.status !== 400) return;
		if (!HTML_TYPE.test(response.headers.get('content-type') || '')) return;
		const target = typeof input === 'string' ? input : input instanceof Request ? input.url : String(input);
		const url = new URL(target, location.href);
		if (url.origin !== location.origin || !API.test(url.pathname) || url.pathname === REPORT_ROUTE) return;
		const method = String(init?.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
		const path = url.pathname.replace(UUID, '{id}');
		const key = `${method} ${path}`;
		const now = Date.now();
		if (sent.has(key) && now - sent.get(key) < REPEAT_MS) return;
		sent.set(key, now);
		count += 1;
		// Copy before the page reads the body; the page's response stays unread.
		response
			.clone()
			.text()
			.then((page) => page.slice(0, MAX_PAGE).match(REQUEST_ID)?.[1] || '')
			.catch(() => '')
			.then((requestId) => send({ method, path, requestId }));
	};

	window.fetch = function (input, init) {
		const result = nativeFetch.apply(this, arguments);
		result.then(
			(response) => {
				try {
					inspect(input, init, response);
				} catch (error) {
					console.debug('[kdkp] waf report:', error);
				}
			},
			() => {},
		);
		return result;
	};

	// Build tag badge (docs/image.md, "Build tag badge"): the Docker build writes kdkp/build-tag.json with the
	// immutable image tag; the badge shows it, so a rolled-out deployment is recognizable in the UI. Local builds
	// write no file, the fetch 404s and no badge appears.
	fetch('/static/kdkp/build-tag.json')
		.then((response) => (response.ok ? response.json() : null))
		.then((info) => {
			if (!info || !info.build) return;
			const badge = document.createElement('div');
			badge.textContent = info.build;
			badge.title = 'Bebbi Bot Build';
			badge.style.cssText =
				'position:fixed;left:6px;bottom:6px;z-index:20;font-size:10px;line-height:1.4;padding:2px 6px;' +
				'border-radius:6px;color:#9ca3af;user-select:text';
			document.body.append(badge);
		})
		.catch(() => {});
})();
