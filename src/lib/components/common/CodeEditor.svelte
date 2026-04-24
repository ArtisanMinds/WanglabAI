<script lang="ts">
	import '$lib/utils/codemirror';

	import { basicSetup, EditorView } from 'codemirror';
	import { keymap, placeholder } from '@codemirror/view';
	import { Compartment, EditorState } from '@codemirror/state';

	import { acceptCompletion } from '@codemirror/autocomplete';
	import { indentWithTab } from '@codemirror/commands';

	import { indentUnit, HighlightStyle, syntaxHighlighting } from '@codemirror/language';
	import { languages } from '@codemirror/language-data';
	import { tags } from '@lezer/highlight';

	import { oneDark } from '@codemirror/theme-one-dark';

	import { onMount, createEventDispatcher, getContext, tick, onDestroy } from 'svelte';

	import PyodideWorker from '$lib/workers/pyodide.worker?worker';

	import { formatPythonCode } from '$lib/apis/utils';
	import { toast } from 'svelte-sonner';
	import { user, settings } from '$lib/stores';
	import {
		DEFAULT_HIGHLIGHTER_THEME,
		ensureShikiHighlighter,
		getEditorChromeTheme,
		normalizeHighlighterTheme,
		resolveRuntimeHighlighterThemeId,
		resolveShikiLanguage
	} from '$lib/utils/lobehub-chat-appearance';

	// GitHub Light fallback theme (VS Code style)
	const githubLightHighlight = HighlightStyle.define([
		{ tag: tags.keyword, color: '#0070c1' },
		{ tag: tags.controlKeyword, color: '#af00db' },
		{ tag: tags.operatorKeyword, color: '#0070c1' },
		{ tag: tags.definitionKeyword, color: '#0070c1' },
		{ tag: tags.moduleKeyword, color: '#af00db' },
		{ tag: tags.comment, color: '#6a737d', fontStyle: 'italic' },
		{ tag: tags.string, color: '#a31515' },
		{ tag: tags.number, color: '#098658' },
		{ tag: tags.bool, color: '#0070c1' },
		{ tag: tags.null, color: '#0070c1' },
		{ tag: tags.function(tags.variableName), color: '#795e26' },
		{ tag: tags.function(tags.propertyName), color: '#795e26' },
		{ tag: tags.definition(tags.variableName), color: '#001080' },
		{ tag: tags.definition(tags.propertyName), color: '#001080' },
		{ tag: tags.variableName, color: '#001080' },
		{ tag: tags.propertyName, color: '#001080' },
		{ tag: tags.className, color: '#267f99' },
		{ tag: tags.typeName, color: '#267f99' },
		{ tag: tags.tagName, color: '#800000' },
		{ tag: tags.attributeName, color: '#e50000' },
		{ tag: tags.operator, color: '#000000' },
		{ tag: tags.punctuation, color: '#000000' },
		{ tag: tags.bracket, color: '#000000' },
		{ tag: tags.meta, color: '#af00db' },
		{ tag: tags.atom, color: '#0070c1' },
		{ tag: tags.self, color: '#0070c1' },
		{ tag: tags.special(tags.variableName), color: '#af00db' },
		{ tag: tags.regexp, color: '#811f3f' },
		{ tag: tags.escape, color: '#ee0000' },
		{ tag: tags.link, color: '#0070c1', textDecoration: 'underline' },
		{ tag: tags.heading, color: '#800000', fontWeight: 'bold' }
	]);
	const githubLight = [syntaxHighlighting(githubLightHighlight)];

	const dispatch = createEventDispatcher();
	const i18n = getContext('i18n');

	export let boilerplate = '';
	export let value = '';
	export let wrapCode = false;

	export let onSave = () => {};
	export let onChange = () => {};

	let _value = '';

	$: if (value) {
		updateValue();
	}

	const updateValue = () => {
		if (_value !== value) {
			const changes = findChanges(_value, value);
			_value = value;

			if (codeEditor && changes.length > 0) {
				codeEditor.dispatch({ changes });
			}
		}
	};

	/**
	 * Finds multiple diffs in two strings and generates minimal change edits.
	 */
	function findChanges(oldStr: string, newStr: string) {
		// Find the start of the difference
		let start = 0;
		while (start < oldStr.length && start < newStr.length && oldStr[start] === newStr[start]) {
			start++;
		}
		// If equal, nothing to change
		if (oldStr === newStr) return [];
		// Find the end of the difference by comparing backwards
		let endOld = oldStr.length,
			endNew = newStr.length;
		while (endOld > start && endNew > start && oldStr[endOld - 1] === newStr[endNew - 1]) {
			endOld--;
			endNew--;
		}
		return [
			{
				from: start,
				to: endOld,
				insert: newStr.slice(start, endNew)
			}
		];
	}

	export let id = '';
	export let lang = '';

	let codeEditor: EditorView | null = null;

	export const focus = () => {
		codeEditor?.focus();
	};

	let isDarkMode = false;
	let editorChromeTheme = new Compartment();
	let editorSyntaxTheme = new Compartment();
	let editorLanguage = new Compartment();
	let editorLineWrapping = new Compartment();
	let themeApplyRequestId = 0;

	const getLang = async () => {
		const language = languages.find((l) => l.alias.includes(lang));
		return await language?.load();
	};

	let pyodideWorkerInstance = null;

	const getPyodideWorker = () => {
		if (!pyodideWorkerInstance) {
			pyodideWorkerInstance = new PyodideWorker(); // Your worker constructor
		}
		return pyodideWorkerInstance;
	};

	// Generate unique IDs for requests
	let _formatReqId = 0;

	const formatPythonCodePyodide = (code) => {
		return new Promise((resolve, reject) => {
			const id = `format-${++_formatReqId}`;
			let timeout;
			const worker = getPyodideWorker();

			const startTag = `--||CODE-START-${id}||--`;
			const endTag = `--||CODE-END-${id}||--`;

			const script = `
import black
print("${startTag}")
print(black.format_str("""${code.replace(/\\/g, '\\\\').replace(/`/g, '\\`').replace(/"/g, '\\"')}""", mode=black.Mode()))
print("${endTag}")
`;

			const packages = ['black'];

			function handleMessage(event) {
				const { id: eventId, stdout, stderr } = event.data;
				if (eventId !== id) return; // Only handle our message
				clearTimeout(timeout);
				worker.removeEventListener('message', handleMessage);
				worker.removeEventListener('error', handleError);

				if (stderr) {
					reject(stderr);
				} else {
					function extractBetweenDelimiters(stdout, start, end) {
						console.log('stdout', stdout);
						const startIdx = stdout.indexOf(start);
						const endIdx = stdout.indexOf(end, startIdx + start.length);
						if (startIdx === -1 || endIdx === -1) return null;
						return stdout.slice(startIdx + start.length, endIdx).trim();
					}

					const formatted = extractBetweenDelimiters(
						stdout && typeof stdout === 'string' ? stdout : '',
						startTag,
						endTag
					);

					resolve({ code: formatted });
				}
			}

			function handleError(event) {
				clearTimeout(timeout);
				worker.removeEventListener('message', handleMessage);
				worker.removeEventListener('error', handleError);
				reject(event.message || 'Pyodide worker error');
			}

			worker.addEventListener('message', handleMessage);
			worker.addEventListener('error', handleError);

			// Send to worker
			worker.postMessage({ id, code: script, packages });

			// Timeout
			timeout = setTimeout(() => {
				worker.removeEventListener('message', handleMessage);
				worker.removeEventListener('error', handleError);
				try {
					worker.terminate();
				} catch {}
				pyodideWorkerInstance = null;
				reject('Execution Time Limit Exceeded');
			}, 60000);
		});
	};

	export const formatPythonCodeHandler = async () => {
		if (codeEditor) {
			const res = await (
				$user?.role === 'admin'
					? formatPythonCode(localStorage.token, _value)
					: formatPythonCodePyodide(_value)
			).catch((error) => {
				toast.error(`${error}`);
				return null;
			});
			if (res && res.code) {
				const formattedCode = res.code;
				codeEditor.dispatch({
					changes: [{ from: 0, to: codeEditor.state.doc.length, insert: formattedCode }]
				});

				_value = formattedCode;
				onChange(_value);
				await tick();

				toast.success($i18n.t('Code formatted successfully'));
				return true;
			}
			return false;
		}
		return false;
	};

	let extensions = [
		basicSetup,
		keymap.of([{ key: 'Tab', run: acceptCompletion }, indentWithTab]),
		indentUnit.of('    '),
		placeholder($i18n.t('Enter your code here...')),
		EditorView.updateListener.of((e) => {
			if (e.docChanged) {
				_value = e.state.doc.toString();
				onChange(_value);
			}
		}),
		editorChromeTheme.of([]),
		editorSyntaxTheme.of([]),
		editorLanguage.of([]),
		editorLineWrapping.of(wrapCode ? EditorView.lineWrapping : [])
	];

	$: if (codeEditor) {
		codeEditor.dispatch({
			effects: editorLineWrapping.reconfigure(wrapCode ? EditorView.lineWrapping : [])
		});
	}

	$: if (lang) {
		setLanguage();
		applyHighlighterTheme();
	}

	$: if (codeEditor) {
		$settings?.highlighterTheme;
		applyHighlighterTheme();
	}

	const setLanguage = async () => {
		const language = await getLang();
		if (language && codeEditor) {
			codeEditor.dispatch({
				effects: editorLanguage.reconfigure(language)
			});
		}
	};

	const buildEditorChromeExtension = (chromeTheme: any, darkMode: boolean) =>
		EditorView.theme(
			{
				'&': {
					backgroundColor: chromeTheme.surface.background,
					color: chromeTheme.surface.foreground,
					height: '100%'
				},
				'.cm-activeLine': {
					backgroundColor: chromeTheme.lineHighlight
				},
				'.cm-activeLineGutter': {
					backgroundColor: chromeTheme.lineHighlight,
					color: chromeTheme.surface.foreground
				},
				'.cm-content': {
					caretColor: chromeTheme.caret,
					fontFamily: chromeTheme.fontFamily,
					minHeight: '100%',
					padding: '12px 14px'
				},
				'.cm-cursor, .cm-dropCursor': {
					borderLeftColor: chromeTheme.caret
				},
				'.cm-focused .cm-selectionBackground, .cm-line::selection, .cm-selectionLayer .cm-selectionBackground':
					{
						backgroundColor: chromeTheme.selection
					},
				'.cm-gutters': {
					backgroundColor: chromeTheme.surface.background,
					border: 'none',
					color: chromeTheme.gutterForeground
				},
				'.cm-placeholder': {
					color: chromeTheme.gutterForeground
				},
				'.cm-scroller': {
					backgroundColor: chromeTheme.surface.background,
					color: chromeTheme.surface.foreground,
					fontFamily: chromeTheme.fontFamily,
					overflow: 'auto'
				},
				'.cm-selectionBackground, ::selection': {
					backgroundColor: chromeTheme.selection
				}
			},
			{ dark: darkMode }
		);

	const applyFallbackTheme = async (darkMode: boolean) => {
		if (!codeEditor) return;

		const chromeTheme = await getEditorChromeTheme(DEFAULT_HIGHLIGHTER_THEME, darkMode);
		codeEditor.dispatch({
			effects: [
				editorChromeTheme.reconfigure(buildEditorChromeExtension(chromeTheme, darkMode)),
				editorSyntaxTheme.reconfigure(darkMode ? oneDark : githubLight)
			]
		});
	};

	const applyHighlighterTheme = async () => {
		if (!codeEditor || typeof document === 'undefined') return;

		const currentRequestId = ++themeApplyRequestId;
		const darkMode = document.documentElement.classList.contains('dark');
		const selectedTheme = normalizeHighlighterTheme(
			$settings?.highlighterTheme ?? DEFAULT_HIGHLIGHTER_THEME
		);
		const runtimeThemeId = resolveRuntimeHighlighterThemeId(selectedTheme, darkMode);

		try {
			const [shikiModule, highlighter, resolvedLanguage, chromeTheme] = await Promise.all([
				import('codemirror-shiki'),
				ensureShikiHighlighter(lang, selectedTheme, darkMode),
				resolveShikiLanguage(lang),
				getEditorChromeTheme(selectedTheme, darkMode)
			]);

			if (!codeEditor || currentRequestId !== themeApplyRequestId) return;

			codeEditor.dispatch({
				effects: [
					editorChromeTheme.reconfigure(buildEditorChromeExtension(chromeTheme, darkMode)),
					editorSyntaxTheme.reconfigure(
						shikiModule.default({
							highlighter,
							language: resolvedLanguage,
							theme: runtimeThemeId
						})
					)
				]
			});
		} catch (error) {
			console.error('Failed to apply shiki theme to CodeMirror', error);
			if (!codeEditor || currentRequestId !== themeApplyRequestId) return;
			await applyFallbackTheme(darkMode);
		}
	};

	onMount(() => {
		if (value === '') {
			value = boilerplate;
		}

		_value = value;

		// Check if html class has dark mode
		isDarkMode = document.documentElement.classList.contains('dark');

		// python code editor, highlight python code
		codeEditor = new EditorView({
			state: EditorState.create({
				doc: _value,
				extensions: extensions
			}),
			parent: document.getElementById(`code-textarea-${id}`)
		});

		void applyHighlighterTheme();

		// listen to html class changes this should fire only when dark mode is toggled
		const observer = new MutationObserver((mutations) => {
			mutations.forEach((mutation) => {
				if (mutation.type === 'attributes' && mutation.attributeName === 'class') {
					const _isDarkMode = document.documentElement.classList.contains('dark');

					if (_isDarkMode !== isDarkMode) {
						isDarkMode = _isDarkMode;
						void applyHighlighterTheme();
					}
				}
			});
		});

		observer.observe(document.documentElement, {
			attributes: true,
			attributeFilter: ['class']
		});

		const keydownHandler = async (e) => {
			if ((e.ctrlKey || e.metaKey) && e.key === 's') {
				e.preventDefault();

				onSave();
			}

			// Format code when Ctrl + Shift + F is pressed
			if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key === 'f') {
				e.preventDefault();
				await formatPythonCodeHandler();
			}
		};

		document.addEventListener('keydown', keydownHandler);

		return () => {
			observer.disconnect();
			document.removeEventListener('keydown', keydownHandler);
			// Must destroy EditorView so CodeMirror releases internal DOMObserver and DOM refs
			if (codeEditor) {
				codeEditor.destroy();
				codeEditor = null;
			}
		};
	});

	onDestroy(() => {
		if (pyodideWorkerInstance) {
			pyodideWorkerInstance.terminate();
		}
	});
</script>

<div id="code-textarea-{id}" class="h-full w-full text-sm"></div>
