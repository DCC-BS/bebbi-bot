// Feedback button (docs/feedback.md).
//
// loader.js loads this file on every page. It shows a "Feedback" button and a form (rating, text, up to two
// images) and posts the form to /api/v1/dcc/feedback (image/site-packages/user_feedback.py), which creates a GitHub
// issue, as the feedback-control layer does in the other DCC apps. The button appears only when that route answers
// {"enabled": true}: the hook is on and the user is signed in.
// Everything lives in a shadow root on <body>, so neither side's CSS reaches the other. It reads no Open WebUI markup,
// only localStorage.token, the "dark" class and the language of <html>, and the path.
(() => {
	'use strict';

	const ROUTE = '/api/v1/dcc/feedback';
	const CHAT_PATH = /^\/c\/([0-9a-fA-F-]{36})$/;
	const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/webp'];
	const CHECK_MS = 1500;
	const CLOSE_AFTER_MS = 4000;
	// The values of feedback-control (DCC-BS/nuxt-layers), so the issues of all apps read alike.
	const RATINGS = [
		['poor', '😕'],
		['okay', '😐'],
		['good', '🙂'],
		['great', '😀'],
		['excellent', '🤩'],
	];

	const TEXT = {
		de: {
			open: 'Feedback geben',
			close: 'Schliessen',
			title: 'Teile deine Gedanken',
			rating: 'Wie würdest du deine Erfahrung bewerten?',
			ratings: { poor: 'Schlecht', okay: 'Okay', good: 'Gut', great: 'Sehr gut', excellent: 'Ausgezeichnet' },
			message: 'Sag uns deine Meinung',
			placeholder: 'Dein Feedback hilft uns, besser zu werden...',
			sensitive: 'Bitte keine Personendaten oder vertraulichen Inhalte.',
			sent: 'Das senden wir mit',
			sentHelp:
				'Deine E-Mail-Adresse, damit wir dich bei Rückfragen erreichen. Dazu den Bereich von Bebbi Bot, in dem du gerade bist (z. B. Chat), die Software-Version, deine Sprache, die Fenstergrösse und deinen Browser. Den Inhalt deiner Chats senden wir nicht.',
			chat: 'Kennung dieses Chats mitsenden',
			chatHelp: 'Nur die Kennung, nicht den Inhalt des Chats.',
			images: 'Bilder',
			addImage: 'Bild auswählen',
			imagesHelp: (n, mb) => `Höchstens ${n} Bilder (PNG, JPEG, WebP), je bis ${mb} MB. Ein Bildschirmfoto kannst du auch einfügen (Ctrl+V).`,
			imagesWarning: 'Keine Personendaten, vertraulichen Dokumente oder Bildschirmfotos davon.',
			remove: 'Entfernen',
			submit: 'Feedback senden',
			submitting: 'Wird gesendet...',
			thanks: 'Vielen Dank für dein Feedback!',
			thanksMessage: 'Wir nutzen es, um Bebbi Bot zu verbessern.',
			needRating: 'Bitte wähle eine Bewertung aus.',
			needMessage: 'Bitte schreibe uns, was dir aufgefallen ist.',
			tooMany: (n) => `Du kannst höchstens ${n} Bilder anhängen.`,
			tooLarge: (name, mb) => `«${name}» ist zu gross (höchstens ${mb} MB).`,
			notImage: 'Nur Bilder (PNG, JPEG, WebP) können angehängt werden.',
			failed: 'Das Feedback konnte nicht gesendet werden. Bitte versuche es später nochmals.',
		},
		en: {
			open: 'Give feedback',
			close: 'Close',
			title: 'Share your thoughts',
			rating: 'How would you rate your experience?',
			ratings: { poor: 'Poor', okay: 'Okay', good: 'Good', great: 'Great', excellent: 'Excellent' },
			message: 'Tell us what you think',
			placeholder: 'Your feedback helps us improve...',
			sensitive: 'Please no personal data or confidential content.',
			sent: 'What we send along',
			sentHelp:
				'Your e-mail address, so we can reach you with questions. Also the area of Bebbi Bot you are in (e.g. chat), the software version, your language, the window size and your browser. We do not send the content of your chats.',
			chat: "Send this chat's ID",
			chatHelp: 'Only the ID, not the content of the chat.',
			images: 'Images',
			addImage: 'Choose image',
			imagesHelp: (n, mb) => `At most ${n} images (PNG, JPEG, WebP), up to ${mb} MB each. You can also paste a screenshot (Ctrl+V).`,
			imagesWarning: 'No personal data, confidential documents or screenshots of them.',
			remove: 'Remove',
			submit: 'Send feedback',
			submitting: 'Sending...',
			thanks: 'Thank you for your feedback!',
			thanksMessage: 'We use it to improve Bebbi Bot.',
			needRating: 'Please choose a rating.',
			needMessage: 'Please tell us what you noticed.',
			tooMany: (n) => `You can attach at most ${n} images.`,
			tooLarge: (name, mb) => `"${name}" is too large (at most ${mb} MB).`,
			notImage: 'Only images (PNG, JPEG, WebP) can be attached.',
			failed: 'The feedback could not be sent. Please try again later.',
		},
	};

	const ICON_CHAT =
		'<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.8" stroke="currentColor" aria-hidden="true">' +
		'<path stroke-linecap="round" stroke-linejoin="round" d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';
	const ICON_X =
		'<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" aria-hidden="true">' +
		'<path stroke-linecap="round" stroke-linejoin="round" d="M6 18 18 6M6 6l12 12"/></svg>';
	const ICON_CHECK =
		'<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2.5" stroke="currentColor" aria-hidden="true">' +
		'<path stroke-linecap="round" stroke-linejoin="round" d="m4.5 12.75 6 6 9-13.5"/></svg>';

	// The button is a tab at the right edge, half way up: the corners belong to Open WebUI (send button bottom right
	// on a narrow window, user menu bottom left, chat controls top right). The form opens in the bottom right corner.
	// rem, so the form follows Open WebUI's interface scale. z-index 40: above the chat, below Open WebUI's menus and dialogs.
	const CSS = `
:host{--bg:#fff;--fg:#111827;--muted:#6b7280;--line:#e5e7eb;--soft:rgba(0,0,0,.05);--primary:#000;--on-primary:#fff;
	--warn:#b45309;--error:#b91c1c;--error-bg:#fef2f2}
:host(.dark){--bg:#171717;--fg:#f3f4f6;--muted:#9ca3af;--line:#333;--soft:rgba(255,255,255,.08);--primary:#fff;
	--on-primary:#000;--warn:#fbbf24;--error:#fca5a5;--error-bg:rgba(127,29,29,.35)}
*{box-sizing:border-box}
.box{font-size:.875rem;line-height:1.4;color:var(--fg)}
.wrap{position:fixed;right:2.75rem;bottom:1rem;z-index:40}
button{font:inherit;color:inherit;cursor:pointer;background:none;border:0;padding:0}
button:focus-visible,textarea:focus-visible,input:focus-visible+span,.rating input:focus-visible+span{
	outline:2px solid var(--fg);outline-offset:2px}
.open{position:fixed;right:0;top:50%;z-index:40;transform:translateY(-50%);display:flex;align-items:center;gap:.4rem;
	writing-mode:vertical-rl;padding:.7rem .35rem;border-radius:.6rem 0 0 .6rem;background:var(--bg);
	border:1px solid var(--line);border-right:0;box-shadow:0 1px 4px rgba(0,0,0,.12);font-weight:500;
	transition:background-color .15s}
.open b{font-weight:inherit;transform:rotate(180deg)}
.open span{display:flex}
.open:hover{background:color-mix(in srgb,var(--bg) 92%,var(--fg))}
.open svg{width:1rem;height:1rem}
.panel{display:flex;flex-direction:column;width:min(24rem,calc(100vw - 1.5rem));max-height:calc(100dvh - 2rem);
	background:var(--bg);border:1px solid var(--line);border-radius:1rem;box-shadow:0 8px 30px rgba(0,0,0,.18)}
.head{display:flex;align-items:center;justify-content:space-between;gap:.5rem;padding:.75rem 1rem .5rem}
.head h2{margin:0;font-size:1.05rem;font-weight:700}
.icon{display:inline-flex;align-items:center;justify-content:center;width:1.75rem;height:1.75rem;border-radius:.5rem;
	color:var(--muted)}
.icon:hover{background:var(--soft);color:var(--fg)}
.icon svg{width:1rem;height:1rem}
.body{display:flex;flex-direction:column;gap:1.1rem;min-height:0;overflow-y:auto;padding:0 1rem .75rem}
.field{display:flex;flex-direction:column;gap:.4rem;margin:0;padding:0;border:0;min-width:0}
.label{font-size:.875rem;font-weight:500;color:var(--muted);padding:0}
.help{font-size:.7rem;color:var(--muted)}
.warn{font-size:.7rem;color:var(--warn)}
.ratings{display:flex;gap:.25rem}
.rating{flex:1;min-width:0;cursor:pointer}
.rating input{position:absolute;opacity:0;pointer-events:none}
.rating span{display:flex;flex-direction:column;align-items:center;gap:.2rem;padding:.35rem 0;border-radius:.5rem;
	border:1px solid var(--line);font-size:.55rem;color:var(--muted);white-space:nowrap;overflow:hidden;
	transition:background-color .15s}
.rating span::before{content:attr(data-emoji);font-size:1.25rem;line-height:1}
.rating i{max-width:100%;overflow:hidden;text-overflow:ellipsis;font-style:normal}
.rating:hover span{background:var(--soft)}
.rating input:checked+span{border-color:var(--fg);background:var(--soft);color:var(--fg)}
textarea{width:100%;min-height:6rem;resize:vertical;padding:.5rem .65rem;border-radius:.5rem;border:1px solid var(--line);
	background:transparent;color:var(--fg);font:inherit}
textarea::placeholder{color:var(--muted)}
.check{display:flex;align-items:flex-start;gap:.5rem;cursor:pointer}
.check input{margin:.15rem 0 0;width:1rem;height:1rem;accent-color:var(--primary);flex:none}
.files{display:flex;flex-direction:column;gap:.3rem;margin:0;padding:0;list-style:none}
.files li{display:flex;align-items:center;justify-content:space-between;gap:.5rem;padding:.25rem .25rem .25rem .6rem;
	border:1px solid var(--line);border-radius:.5rem}
.files li span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pick{align-self:flex-start;padding:.3rem .7rem;border-radius:.5rem;border:1px solid var(--line)}
.pick:hover{background:var(--soft)}
.pick:disabled{opacity:.5;cursor:default}
.foot{display:flex;flex-direction:column;gap:.6rem;padding:.75rem 1rem;border-top:1px solid var(--line)}
.error{margin:0;padding:.5rem .65rem;border-radius:.5rem;background:var(--error-bg);color:var(--error)}
.send{width:100%;padding:.5rem 1rem;border-radius:.6rem;background:var(--primary);color:var(--on-primary);font-weight:500}
.send:disabled{opacity:.6;cursor:default}
.thanks{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:.75rem;min-height:12rem;
	padding:1rem;text-align:center}
.thanks div{display:flex;align-items:center;justify-content:center;width:3.5rem;height:3.5rem;border-radius:9999px;
	background:#22c55e;color:#fff}
.thanks svg{width:2rem;height:2rem}
.thanks h2{margin:0;font-size:1.05rem;font-weight:700}
.thanks p{margin:0;color:var(--muted)}
[hidden]{display:none!important}
@media (max-width:640px){.wrap{right:.75rem}.body{padding:0 .75rem .75rem}.rating i{letter-spacing:-.03em}.open{padding:.5rem .2rem;opacity:.75}.open b{display:none}}
@media print{.box{display:none}}`;

	const text = () => {
		const lang = document.documentElement.lang || localStorage.getItem('locale') || navigator.language || 'de';
		return lang.toLowerCase().startsWith('de') ? TEXT.de : TEXT.en;
	};

	const el = (tag, attrs = {}, ...children) => {
		const node = document.createElement(tag);
		for (const [key, value] of Object.entries(attrs)) {
			if (key === 'html') node.innerHTML = value; // only the icon constants above
			else if (key.startsWith('on')) value && node.addEventListener(key.slice(2), value);
			else if (value === true) node.setAttribute(key, '');
			else if (value !== false && value != null) node.setAttribute(key, value);
		}
		node.append(...children.filter((child) => child != null && child !== false));
		return node;
	};

	const authHeaders = () => (localStorage.token ? { Authorization: `Bearer ${localStorage.token}` } : {});

	// What the user has entered; kept while the form is closed, cleared once it was sent.
	const empty = () => ({ rating: '', message: '', chat: false, files: [] });
	let form = empty();
	let config = null; // the route's answer; null until it is known
	let checkedToken = null; // the token the route was last asked with
	let asking = false;
	let host, root, box, wrap, opener, panel, closeTimer;

	const fileError = (file, count) => {
		const t = text();
		if (count >= config.max_files) return t.tooMany(config.max_files);
		if (!IMAGE_TYPES.includes(file.type)) return t.notImage;
		if (file.size > config.max_file_bytes) return t.tooLarge(file.name, Math.floor(config.max_file_bytes / 1e6));
		return null;
	};

	const close = () => {
		clearTimeout(closeTimer);
		if (!panel) return;
		const hadFocus = root.activeElement && panel.contains(root.activeElement);
		panel.remove();
		panel = null;
		opener.setAttribute('aria-expanded', 'false');
		if (hadFocus) opener.focus();
	};

	const showThanks = () => {
		const t = text();
		form = empty();
		panel.replaceChildren(
			el('div', { class: 'head' }, el('span'), closeButton(t)),
			el('div', { class: 'thanks', role: 'status' }, el('div', { html: ICON_CHECK }), el('h2', {}, t.thanks), el('p', {}, t.thanksMessage)),
		);
		closeTimer = setTimeout(close, CLOSE_AFTER_MS);
	};

	const closeButton = (t) => el('button', { type: 'button', class: 'icon', 'aria-label': t.close, title: t.close, html: ICON_X, onclick: close });

	const buildPanel = () => {
		const t = text();
		const megabytes = Math.floor(config.max_file_bytes / 1e6);
		const chatId = location.pathname.match(CHAT_PATH)?.[1];
		const error = el('p', { class: 'error', role: 'alert', hidden: true });
		const fail = (message) => {
			error.textContent = message;
			error.hidden = !message;
		};

		const ratings = el(
			'div',
			{ class: 'ratings' },
			...RATINGS.map(([value, emoji]) => {
				const input = el('input', { type: 'radio', name: 'rating', value, onchange: () => (form.rating = value) });
				input.checked = form.rating === value;
				return el('label', { class: 'rating' }, input, el('span', { 'data-emoji': emoji }, el('i', {}, t.ratings[value])));
			}),
		);

		const message = el('textarea', {
			id: 'message',
			rows: '4',
			maxlength: String(config.max_message),
			placeholder: t.placeholder,
			oninput: () => (form.message = message.value),
		});
		message.value = form.message;

		const check = (key, label, help) => {
			const input = el('input', { type: 'checkbox', onchange: () => (form[key] = input.checked) });
			input.checked = form[key];
			return el('label', { class: 'check' }, input, el('span', {}, label, el('br'), el('span', { class: 'help' }, help)));
		};

		const list = el('ul', { class: 'files' });
		const picker = el('input', { type: 'file', accept: IMAGE_TYPES.join(','), multiple: true, hidden: true });
		const pick = el('button', { type: 'button', class: 'pick', onclick: () => picker.click() }, t.addImage);
		const showFiles = () => {
			list.replaceChildren(
				...form.files.map((file) =>
					el(
						'li',
						{},
						el('span', {}, file.name),
						el('button', {
							type: 'button',
							class: 'icon',
							'aria-label': `${t.remove}: ${file.name}`,
							title: t.remove,
							html: ICON_X,
							onclick: () => {
								form.files = form.files.filter((other) => other !== file);
								showFiles();
							},
						}),
					),
				),
			);
			list.hidden = !form.files.length;
			pick.disabled = form.files.length >= config.max_files;
		};
		const addFiles = (files) => {
			fail('');
			for (const file of files) {
				const problem = fileError(file, form.files.length);
				if (problem) fail(problem);
				else form.files.push(file);
			}
			showFiles();
		};
		picker.addEventListener('change', () => {
			addFiles([...picker.files]);
			picker.value = '';
		});
		showFiles();

		// A pasted image is taken wherever the cursor is in the form, the text field included.
		const paste = (event) => {
			const images = [...(event.clipboardData?.files || [])].filter((file) => file.type.startsWith('image/'));
			if (!images.length) return; // text: the browser pastes it into the field
			event.preventDefault();
			addFiles(images);
		};

		const send = el('button', { type: 'submit', class: 'send' }, t.submit);
		const submit = async (event) => {
			event.preventDefault();
			if (send.disabled) return;
			if (!form.rating) return fail(t.needRating);
			if (!form.message.trim()) return fail(t.needMessage);
			fail('');
			const body = new FormData();
			body.set('rating', form.rating);
			body.set('message', form.message.trim());
			body.set('page', { '': 'home', c: 'chat', s: 'shared' }[location.pathname.split('/')[1]] ?? location.pathname.split('/')[1]);
			if (form.chat && chatId && location.pathname.match(CHAT_PATH)?.[1] === chatId) body.set('chat_id', chatId);
			body.set('language', document.documentElement.lang || '');
			body.set('viewport', `${window.innerWidth}x${window.innerHeight}`);
			for (const file of form.files) body.append('attachments', file, file.name);
			send.disabled = true;
			send.textContent = t.submitting;
			try {
				const response = await fetch(ROUTE, { method: 'POST', headers: authHeaders(), credentials: 'same-origin', body });
				if (response.status === 201) return showThanks();
				// The route's own refusals (4xx) say what to change; anything else is "try again later".
				const detail = response.status < 500 ? (await response.json().catch(() => null))?.detail : null;
				fail(typeof detail === 'string' && detail ? detail : t.failed);
			} catch {
				fail(t.failed);
			}
			send.disabled = false;
			send.textContent = t.submit;
		};

		return el(
			'form',
			{ class: 'panel', role: 'dialog', 'aria-labelledby': 'title', novalidate: true, onsubmit: submit, onpaste: config.attachments && paste },
			el('div', { class: 'head' }, el('h2', { id: 'title' }, t.title), closeButton(t)),
			el(
				'div',
				{ class: 'body' },
				el('fieldset', { class: 'field' }, el('legend', { class: 'label' }, t.rating), ratings),
				el('div', { class: 'field' }, el('label', { class: 'label', for: 'message' }, t.message), message, el('span', { class: 'warn' }, t.sensitive)),
				chatId ? check('chat', t.chat, t.chatHelp) : null,
				config.attachments
					? el(
							'div',
							{ class: 'field' },
							el('span', { class: 'label' }, t.images),
							list,
							picker,
							pick,
							el('span', { class: 'help' }, t.imagesHelp(config.max_files, megabytes)),
							el('span', { class: 'warn' }, t.imagesWarning),
						)
					: null,
				el('div', { class: 'field sent' }, el('span', { class: 'label' }, t.sent), el('span', { class: 'help' }, t.sentHelp)),
			),
			el('div', { class: 'foot' }, error, send),
		);
	};

	const open = () => {
		close();
		panel = buildPanel();
		wrap.append(panel);
		opener.setAttribute('aria-expanded', 'true');
		(panel.querySelector('input[name="rating"]:checked') || panel.querySelector('input[name="rating"]')).focus();
	};

	const mount = () => {
		host = el('div', { id: 'kdkp-feedback' });
		root = host.attachShadow({ mode: 'open' });
		opener = el(
			'button',
			{ type: 'button', class: 'open', 'aria-haspopup': 'dialog', 'aria-expanded': 'false', onclick: () => (panel ? close() : open()) },
			el('span', { html: ICON_CHAT }),
			el('b', {}, 'Feedback'),
		);
		wrap = el('div', { class: 'wrap' });
		box = el('div', { class: 'box', hidden: true }, opener, wrap);
		root.append(el('style', {}, CSS), box);
		// Open WebUI has shortcuts and drop targets on the window: what is typed or dropped in the form stays in it.
		for (const type of ['keydown', 'keyup', 'keypress', 'paste', 'dragover', 'drop']) {
			host.addEventListener(type, (event) => {
				if (type === 'keydown' && event.key === 'Escape') close();
				event.stopPropagation();
			});
		}
		const theme = () => host.classList.toggle('dark', document.documentElement.classList.contains('dark'));
		new MutationObserver(theme).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
		theme();
		document.body.appendChild(host);
	};

	const ask = async (token) => {
		asking = true;
		checkedToken = token;
		try {
			const response = await fetch(ROUTE, { headers: authHeaders(), credentials: 'same-origin' });
			// Hook off: Open WebUI's single-page app answers this path with its HTML page.
			const json = response.ok && (response.headers.get('content-type') || '').includes('application/json');
			const answer = json ? await response.json() : null;
			config = answer?.enabled === true ? answer : null;
		} catch {
			config = null;
			checkedToken = null; // network error: ask again
		}
		asking = false;
	};

	// The login and the logout change the page without a reload, so the token and the path are looked at again and again.
	const check = async () => {
		const token = localStorage.token || null;
		if (token !== checkedToken && !asking) {
			config = null;
			if (token) await ask(token);
			else checkedToken = null;
		}
		const visible = Boolean(config && token && !location.pathname.startsWith('/auth'));
		if (visible && !host) mount();
		if (!host) return;
		if (!visible) close();
		box.hidden = !visible;
		opener.setAttribute('aria-label', text().open);
		opener.title = text().open;
	};

	const start = () => {
		check();
		setInterval(check, CHECK_MS);
	};

	if (document.body) start();
	else document.addEventListener('DOMContentLoaded', start);
})();
