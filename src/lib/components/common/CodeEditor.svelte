<script lang="ts">
	import '$lib/utils/codemirror';

	import { basicSetup, EditorView } from 'codemirror';
	import { keymap, placeholder } from '@codemirror/view';
	import { Annotation, Compartment, EditorSelection, EditorState, Transaction, type ChangeSpec, type Extension, type StateEffect } from '@codemirror/state';

	import { acceptCompletion } from '@codemirror/autocomplete';
	import { indentWithTab } from '@codemirror/commands';

	import { indentUnit, HighlightStyle, syntaxHighlighting } from '@codemirror/language';
	import { languages } from '@codemirror/language-data';
	import { tags } from '@lezer/highlight';

	import { oneDark } from '@codemirror/theme-one-dark';

	import { onMount, getContext } from 'svelte';
	import { settings } from '$lib/stores';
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
		{ tag: tags.invalid, color: '#b91c1c', textDecoration: 'underline wavy' },
		{ tag: tags.escape, color: '#ee0000' },
		{ tag: tags.link, color: '#0070c1', textDecoration: 'underline' },
		{ tag: tags.heading, color: '#800000', fontWeight: 'bold' }
	]);
	const githubLight = [syntaxHighlighting(githubLightHighlight)];

	const i18n = getContext('i18n');
	type EditorSettings = { highlighterTheme?: string };
	type EditorChromeTheme = Awaited<ReturnType<typeof getEditorChromeTheme>>;
	const selectedHighlighterTheme = () =>
		($settings as EditorSettings | undefined)?.highlighterTheme ?? DEFAULT_HIGHLIGHTER_THEME;

	export let boilerplate = '';
	export let value = '';
	export let wrapCode = false;
	export let readOnly = false;
	export let ariaLabel = '';
	export let onCompositionStart = () => {};
	export let onCompositionEnd: (value: string) => void = () => {};
	export let extraExtensions: Extension = [];
	export let caretColor: string | undefined = undefined;
	export let caretWidth: number | undefined = undefined;
	export let onCursorPosition: (position: { line: number; column: number }) => void = () => {};
	export let onDoubleClick: ((line: number) => void) | undefined = undefined;

	export let onSave: (() => void | Promise<void>) | undefined = undefined;
	export let onChange: (value: string) => void = () => {};

	let _value = '';

	const externalEdit = Annotation.define<boolean>();
	const enforceReadOnly = EditorState.transactionFilter.of(transaction =>
		transaction.startState.readOnly && transaction.docChanged && !transaction.annotation(externalEdit) ? [] : transaction
	);
	$: updateValue(value);

	function updateValue(next: string, selection?: { start: number; end: number; direction?: 'forward' | 'backward' | 'none' },
		exactChanges?: ChangeSpec[]) {
		const normalized = next.replace(/\r\n?/g, '\n');
		const changes = exactChanges ?? findChanges(_value, normalized);
		_value = normalized;
		if (codeEditor && (changes.length || selection)) {
			const position = (offset: number) => next.slice(0, offset).replace(/\r\n?/g, '\n').length;
			codeEditor.dispatch({ changes,
				selection: selection && EditorSelection.single(position(selection.direction === 'backward' ? selection.end : selection.start),
					position(selection.direction === 'backward' ? selection.start : selection.end)),
				annotations: [externalEdit.of(true), Transaction.addToHistory.of(false)]
			});
		}
	}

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

	let host: HTMLDivElement;
	let codeEditor: EditorView | null = null;

	export const focus = () => {
		codeEditor?.focus();
	};
	export const hasFocus = () => codeEditor?.hasFocus ?? false;
	export const getSelection = () => {
		const range = codeEditor?.state.selection.main;
		return range ? { start: range.from, end: range.to, direction: range.anchor > range.head ? 'backward' as const : 'forward' as const } : undefined;
	};
	export function focusRange(start: number, end: number) {
		if (!codeEditor) return;
		const length = codeEditor.state.doc.length;
		codeEditor.dispatch({ selection: EditorSelection.single(Math.min(start, length), Math.min(end, length)), scrollIntoView: true });
		codeEditor.focus();
	}
	export function replaceRange(text: string, start: number, end: number) {
		if (!codeEditor || readOnly) return;
		const normalized = text.replace(/\r\n?/g, '\n');
		codeEditor.dispatch({ changes: { from: start, to: end, insert: normalized },
			selection: EditorSelection.single(start + normalized.length), scrollIntoView: true });
	}

	export const replaceExternalDocument = updateValue;
	export const dispatchEffect = (effect: StateEffect<unknown>) => codeEditor?.dispatch({ effects: effect });
	export const runCommand = (command: (view: EditorView) => boolean) => codeEditor ? command(codeEditor) : false;
	export function focusPosition(line: number, column: number) {
		if (!codeEditor) return;
		const row = codeEditor.state.doc.line(Math.min(codeEditor.state.doc.lines, Math.max(1, line)));
		const offset = row.from + Math.min(row.length, Math.max(0, column));
		focusRange(offset, offset);
	}
	function reportCursor(state: EditorState) {
		const head = state.selection.main.head;
		const line = state.doc.lineAt(head);
		onCursorPosition({ line: line.number, column: head - line.from });
	}

	let isDarkMode = false;
	let editorChromeTheme = new Compartment();
	let editorSyntaxTheme = new Compartment();
	let editorLanguage = new Compartment();
	let editorLineWrapping = new Compartment();
	let editorReadOnly = new Compartment();
	let editorExtraExtensions = new Compartment();
	let themeApplyRequestId = 0;

	const getLang = async () => {
		if (lang === 'tex' || lang === 'latex') return (await import('$lib/utils/codemirrorTex')).texLanguage;
		const language = languages.find((l) => l.alias.includes(lang));
		return await language?.load();
	};

	let extensions = [
		basicSetup,
		enforceReadOnly,
		keymap.of([{ key: 'Tab', run: acceptCompletion }, indentWithTab]),
		indentUnit.of('    '),
		placeholder($i18n.t('Enter your code here...')),
		EditorView.updateListener.of((e) => {
			if (e.docChanged) {
				_value = e.state.doc.toString();
				if (e.transactions.some(transaction => transaction.docChanged && !transaction.annotation(externalEdit))) onChange(_value);
			}
			if (e.docChanged || e.selectionSet) reportCursor(e.state);
		}),
		EditorView.domEventHandlers({
			beforeinput: (_event, view) => view.state.readOnly,
			dblclick: (event, view) => {
				if (!onDoubleClick || !(event.target instanceof Element) || !view.contentDOM.contains(event.target)) return;
				const offset = view.posAtCoords({ x: event.clientX, y: event.clientY });
				if (offset != null) onDoubleClick(view.state.doc.lineAt(offset).number);
			},
			compositionstart: (_event, view) => {
				if (!view.state.readOnly) onCompositionStart();
			},
			compositionend: (_event, view) => { requestAnimationFrame(() => {
				if (codeEditor === view) onCompositionEnd(view.state.doc.toString());
			}); }
		}),
		EditorView.contentAttributes.of(view => ({
			'aria-label': ariaLabel || $i18n.t('Enter your code here...'),
			'aria-readonly': String(view.state.readOnly),
			spellcheck: 'false'
		})),
		editorChromeTheme.of([]),
		editorSyntaxTheme.of([]),
		editorLanguage.of([]),
		editorExtraExtensions.of(extraExtensions),
		editorLineWrapping.of(wrapCode ? EditorView.lineWrapping : []),
		editorReadOnly.of([EditorState.readOnly.of(readOnly), EditorView.editable.of(!readOnly)])
	];

	$: if (codeEditor) {
		codeEditor.dispatch({
			effects: editorLineWrapping.reconfigure(wrapCode ? EditorView.lineWrapping : [])
		});
	}

	$: if (codeEditor) {
		codeEditor.dispatch({
			effects: editorReadOnly.reconfigure([
				EditorState.readOnly.of(readOnly),
				EditorView.editable.of(!readOnly)
			])
		});
	}
	$: if (codeEditor) codeEditor.dispatch({ effects: editorExtraExtensions.reconfigure(extraExtensions) });

	$: if (lang) {
		setLanguage();
		applyHighlighterTheme();
	}

	$: if (codeEditor) {
		selectedHighlighterTheme();
		applyHighlighterTheme();
	}

	const setLanguage = async () => {
		const requested = lang;
		const language = await getLang();
		if (lang === requested && codeEditor) {
			codeEditor.dispatch({
				effects: editorLanguage.reconfigure(language ?? [])
			});
		}
	};

	const buildEditorChromeExtension = (chromeTheme: EditorChromeTheme, darkMode: boolean) =>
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
					color: chromeTheme.surface.foreground,
					caretColor: `var(--code-editor-caret-color, ${chromeTheme.caret})`,
					fontFamily: chromeTheme.fontFamily,
					minHeight: '100%',
					padding: '12px 14px'
				},
				'.cm-cursor, .cm-dropCursor': {
					borderLeftColor: `var(--code-editor-caret-color, ${chromeTheme.caret})`
				},
				'.cm-cursor': {
					borderLeftWidth: 'var(--code-editor-caret-width, 1.2px)'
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

	const applyNativeTheme = async (darkMode: boolean, requestId: number) => {
		const chromeTheme = await getEditorChromeTheme(DEFAULT_HIGHLIGHTER_THEME, darkMode);
		if (!codeEditor || requestId !== themeApplyRequestId) return;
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
		if (lang === 'tex' || lang === 'latex') return applyNativeTheme(darkMode, currentRequestId);
		const selectedTheme = normalizeHighlighterTheme(selectedHighlighterTheme());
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
							// Use the plugin's async branch: a ready highlighter
							// otherwise dispatches from its constructor during reconfigure.
							highlighter: Promise.resolve(highlighter),
							language: resolvedLanguage,
							theme: runtimeThemeId
						})
					)
				]
			});
		} catch (error) {
			console.error('Failed to apply shiki theme to CodeMirror', error);
			if (!codeEditor || currentRequestId !== themeApplyRequestId) return;
			await applyNativeTheme(darkMode, currentRequestId);
		}
	};

	onMount(() => {
		if (value === '') {
			value = boilerplate;
		}

		_value = value.replace(/\r\n?/g, '\n');

		// Check if html class has dark mode
		isDarkMode = document.documentElement.classList.contains('dark');

		// python code editor, highlight python code
		codeEditor = new EditorView({
			state: EditorState.create({
				doc: _value,
				extensions: extensions
			}),
			parent: host
		});
		reportCursor(codeEditor.state);

		void applyHighlighterTheme();
		void setLanguage();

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

		const keydownHandler = (e: KeyboardEvent) => {
			if (!readOnly && onSave && !e.defaultPrevented && (e.ctrlKey || e.metaKey) && e.key === 's') {
				e.preventDefault();
				void onSave();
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
</script>

<div id="code-textarea-{id}" bind:this={host} class="h-full w-full text-sm" style:--code-editor-caret-color={caretColor}
	style:--code-editor-caret-width={caretWidth ? `${caretWidth}px` : undefined}></div>
