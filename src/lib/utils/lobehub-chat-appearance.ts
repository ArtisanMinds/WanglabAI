import type { MermaidConfig } from 'mermaid';

export type HighlighterThemeOption = {
	displayName: string;
	id: string;
	type?: 'light' | 'dark';
};

export type MermaidThemeOption = {
	background?: string;
	displayName: string;
	id: MermaidThemeId;
};

export type MermaidThemeId = 'lobe-theme' | 'default' | 'base' | 'dark' | 'forest' | 'neutral';

export const DEFAULT_HIGHLIGHTER_THEME = 'lobe-theme';
export const DEFAULT_MERMAID_THEME: MermaidThemeId = 'lobe-theme';
const LOBE_SHIKI_LIGHT_THEME_NAME = 'lobe-theme-light';
const LOBE_SHIKI_DARK_THEME_NAME = 'lobe-theme-dark';

export const LOBE_HIGHLIGHTER_THEMES: HighlighterThemeOption[] = [
	{
		displayName: 'Lobe Theme',
		id: 'lobe-theme'
	}
];

export const LOBE_MERMAID_THEMES: MermaidThemeOption[] = [
	{
		displayName: 'Lobe Theme',
		id: 'lobe-theme'
	},
	{
		background: '#fbf9ff',
		displayName: 'Mermaid Default',
		id: 'default'
	},
	{
		background: '#fffcf8',
		displayName: 'Mermaid Base',
		id: 'base'
	},
	{
		background: '#000',
		displayName: 'Mermaid Dark',
		id: 'dark'
	},
	{
		background: '#f9ffeb',
		displayName: 'Mermaid Forest',
		id: 'forest'
	},
	{
		background: '#fff',
		displayName: 'Mermaid Neutral',
		id: 'neutral'
	}
];

const HIGHLIGHTER_THEME_IDS = new Set(LOBE_HIGHLIGHTER_THEMES.map((item) => item.id));
const MERMAID_THEME_IDS = new Set(LOBE_MERMAID_THEMES.map((item) => item.id));

type Palette = {
	background: string;
	border: string;
	comment: string;
	error: string;
	info: string;
	infoBg: string;
	infoBorder: string;
	infoText: string;
	primaryText: string;
	purple: string;
	secondaryText: string;
	success: string;
	successBg: string;
	successBorder: string;
	successText: string;
	text: string;
	warning: string;
};

const getPalette = (isDark: boolean): Palette =>
	isDark
		? {
				background: '#111827',
				border: '#374151',
				comment: '#6b7280',
				error: '#f87171',
				info: '#60a5fa',
				infoBg: '#0f1f3a',
				infoBorder: '#1d4ed8',
				infoText: '#93c5fd',
				primaryText: '#e5e7eb',
				purple: '#c084fc',
				secondaryText: '#9ca3af',
				success: '#4ade80',
				successBg: '#052e16',
				successBorder: '#15803d',
				successText: '#86efac',
				text: '#e5e7eb',
				warning: '#fbbf24'
			}
		: {
				background: '#ffffff',
				border: '#e5e7eb',
				comment: '#9ca3af',
				error: '#dc2626',
				info: '#2563eb',
				infoBg: '#eff6ff',
				infoBorder: '#bfdbfe',
				infoText: '#1d4ed8',
				primaryText: '#111827',
				purple: '#7c3aed',
				secondaryText: '#4b5563',
				success: '#16a34a',
				successBg: '#ecfdf5',
				successBorder: '#a7f3d0',
				successText: '#047857',
				text: '#111827',
				warning: '#d97706'
			};

const FONT_FAMILY =
	"'HarmonyOS Sans SC', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Inter', ui-sans-serif, system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, 'Noto Sans', 'Hiragino Sans GB', 'Microsoft YaHei', 'WenQuanYi Micro Hei', sans-serif";
export const MONO_FONT_FAMILY =
	"'JetBrains Mono', 'Fira Code', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace";

const getRuntimeHighlighterThemeId = (themeId: string, isDark: boolean) =>
	normalizeHighlighterTheme(themeId) === DEFAULT_HIGHLIGHTER_THEME
		? isDark
			? LOBE_SHIKI_DARK_THEME_NAME
			: LOBE_SHIKI_LIGHT_THEME_NAME
		: normalizeHighlighterTheme(themeId);

export const resolveRuntimeHighlighterThemeId = getRuntimeHighlighterThemeId;

const createLobeShikiTheme = (isDark: boolean) => {
	const palette = getPalette(isDark);

	return {
		colors: {
			'editor.background': palette.background,
			'editor.foreground': palette.primaryText
		},
		displayName: 'Lobe Theme',
		name: isDark ? LOBE_SHIKI_DARK_THEME_NAME : LOBE_SHIKI_LIGHT_THEME_NAME,
		semanticHighlighting: true,
		tokenColors: [
			{ settings: { background: palette.background, foreground: palette.text } },
			{ scope: 'string', settings: { foreground: palette.success } },
			{
				scope: 'punctuation, constant.other.symbol',
				settings: { foreground: palette.info }
			},
			{
				scope: 'constant.character.escape, text.html constant.character.entity.named',
				settings: { foreground: palette.text }
			},
			{
				scope: 'constant.language.boolean, storage.type, storage.modifier, storage.control',
				settings: { foreground: palette.purple }
			},
			{
				scope: 'constant.numeric, keyword.other, variable.object.property, meta.field.declaration entity.name.function, meta.definition.method entity.name.function, entity.name.tag.yaml, meta.object-literal.key, meta.object-literal.key string, support.type.property-name.json, entity.other.attribute-name.id, entity.name.tag',
				settings: { foreground: palette.warning }
			},
			{
				scope: 'keyword, modifier, variable.language.this, support.type.object, constant.language, punctuation, constant.language.json, markup.heading, text.html.markdown beginning.punctuation.definition.list, template.expression.begin, template.expression.end, punctuation.definition.template-expression.begin, punctuation.definition.template-expression.end',
				settings: { foreground: palette.info }
			},
			{
				scope: 'entity.name.function, support.function, meta.function entity.name.function, source.cs meta.method-call meta.method, source.cs entity.name.function, source.python meta.function-call.python, meta.function-call.arguments, entity.name.function.call',
				settings: { foreground: isDark ? '#93c5fd' : '#1d4ed8' }
			},
			{
				scope: 'support.type, constant.other.key, entity.name.type, entity.other.inherited-class, entity.other, entity.name, entity.name.type.class, support.class, meta.use, entity.other.attribute-name.class, source.css entity.name.tag, source.cs meta.class.identifier storage.type, source.cs storage.type, source.cs meta.method.return-type, support.class.component',
				settings: { foreground: palette.warning }
			},
			{
				scope: 'comment, comment punctuation.definition.comment, string.quoted.docstring, source.cs meta.preprocessor',
				settings: { fontStyle: 'italic', foreground: palette.comment }
			},
			{
				scope: 'support.module, support.node, constant.keyword, keyword.control, markup.quote',
				settings: { fontStyle: 'italic', foreground: palette.info }
			},
			{
				scope: 'meta.embedded, source.groovy.embedded, meta.template.expression, meta.jsx.children, SXNested, source.cpp meta.block variable.other, source.php support.other.namespace, source.php meta.use support.class, variable, variable.parameter, support.variable, variable.language, support.constant, meta.definition.variable entity.name.function',
				settings: { foreground: palette.text }
			},
			{
				scope: 'entity.other.attribute-name',
				settings: { foreground: palette.purple }
			},
			{
				scope: 'support.type.property-name.css',
				settings: { foreground: palette.secondaryText }
			},
			{
				scope: 'markup.inline.raw.string.markdown, markup.fenced_code.block.markdown punctuation.definition.markdown',
				settings: { foreground: palette.success }
			},
			{
				scope: 'markup.italic',
				settings: { fontStyle: 'italic', foreground: palette.warning }
			},
			{
				scope: 'markup.bold',
				settings: { fontStyle: 'bold', foreground: palette.warning }
			},
			{
				scope: 'markup.bold markup.italic, markup.italic markup.bold',
				settings: { fontStyle: 'italic bold', foreground: palette.warning }
			},
			{
				scope: 'variable.parameter, variable.parameter.function.language.special.self.python',
				settings: { fontStyle: 'italic', foreground: palette.text }
			},
			{
				scope: 'markup.inserted',
				settings: { foreground: palette.success }
			},
			{
				scope: 'markup.deleted',
				settings: { foreground: palette.error }
			},
			{
				scope: 'markup.underline',
				settings: { fontStyle: 'underline' }
			}
		],
		type: isDark ? 'dark' : 'light'
	};
};

const FALLBACK_SURFACE = {
	background: '#ffffff',
	foreground: '#111827'
};

let shikiModulePromise: Promise<typeof import('shiki')> | null = null;
const SHIKI_LANGUAGE_ALIASES: Record<string, string> = {
	svg: 'xml'
};

const loadShikiModule = async () => {
	if (!shikiModulePromise) {
		shikiModulePromise = import('shiki');
	}

	return await shikiModulePromise;
};

export const normalizeHighlighterTheme = (value: string | null | undefined) =>
	value && HIGHLIGHTER_THEME_IDS.has(value) ? value : DEFAULT_HIGHLIGHTER_THEME;

export const normalizeMermaidTheme = (value: string | null | undefined): MermaidThemeId =>
	value && MERMAID_THEME_IDS.has(value as MermaidThemeId)
		? (value as MermaidThemeId)
		: DEFAULT_MERMAID_THEME;

export const resolveShikiLanguage = async (input: string | null | undefined) => {
	const shiki = await loadShikiModule();
	const normalized = String(input ?? '').trim().toLowerCase();
	if (!normalized) return 'plaintext';
	const canonical = SHIKI_LANGUAGE_ALIASES[normalized] ?? normalized;

	const matched = shiki.bundledLanguagesInfo.find(
		(item) => item.id === canonical || item.aliases?.includes(canonical)
	);

	return matched?.id ?? 'plaintext';
};

const resolveThemeRegistration = (themeId: string, isDark: boolean) =>
	normalizeHighlighterTheme(themeId) === DEFAULT_HIGHLIGHTER_THEME
		? createLobeShikiTheme(isDark)
		: normalizeHighlighterTheme(themeId);

export const ensureShikiHighlighter = async (language: string, themeId: string, isDark: boolean) => {
	const shiki = await loadShikiModule();
	const resolvedLanguage = await resolveShikiLanguage(language);
	const resolvedTheme = resolveThemeRegistration(themeId, isDark);

	return await shiki.getSingletonHighlighter({
		langs: [resolvedLanguage],
		themes: [resolvedTheme as any]
	});
};

export const getShikiSurfaceColors = async (themeId: string, isDark: boolean) => {
	try {
		const highlighter = await ensureShikiHighlighter('plaintext', themeId, isDark);
		const resolvedThemeId = getRuntimeHighlighterThemeId(themeId, isDark);
		const theme = highlighter.getTheme(resolvedThemeId);

		return {
			background: theme?.bg ?? getPalette(isDark).background,
			foreground: theme?.fg ?? getPalette(isDark).primaryText
		};
	} catch {
		return {
			background: getPalette(isDark).background,
			foreground: getPalette(isDark).primaryText
		};
	}
};

export const renderCodeToHtml = async (params: {
	code: string;
	isDark: boolean;
	language: string;
	themeId: string;
}) => {
	const { code, isDark, language, themeId } = params;
	const highlighter = await ensureShikiHighlighter(language, themeId, isDark);
	const resolvedLanguage = await resolveShikiLanguage(language);
	const resolvedThemeId = getRuntimeHighlighterThemeId(themeId, isDark);

	return await highlighter.codeToHtml(code, {
		lang: resolvedLanguage,
		theme: resolvedThemeId
	});
};

export const createMermaidConfig = (
	themeId: MermaidThemeId,
	isDark: boolean
): MermaidConfig => {
	const palette = getPalette(isDark);
	const normalizedTheme = normalizeMermaidTheme(themeId);
	const isLobeTheme = normalizedTheme === DEFAULT_MERMAID_THEME;

	return {
		fontFamily: FONT_FAMILY,
		gantt: { useWidth: 1920 },
		securityLevel: 'loose',
		startOnLoad: false,
		theme: isLobeTheme ? (isDark ? 'dark' : 'neutral') : normalizedTheme,
		themeVariables: isLobeTheme
			? {
					errorBkgColor: palette.comment,
					errorTextColor: palette.comment,
					fontFamily: FONT_FAMILY,
					lineColor: palette.secondaryText,
					mainBkg: palette.background,
					noteBkgColor: palette.infoBg,
					noteTextColor: palette.infoText,
					pie1: palette.info,
					pie2: palette.warning,
					pie3: palette.success,
					pie4: palette.error,
					primaryBorderColor: palette.border,
					primaryColor: palette.background,
					primaryTextColor: palette.text,
					secondaryBorderColor: palette.infoBorder,
					secondaryColor: palette.infoBg,
					secondaryTextColor: palette.infoText,
					tertiaryBorderColor: palette.successBorder,
					tertiaryColor: palette.successBg,
					tertiaryTextColor: palette.successText,
					textColor: palette.text
				}
			: undefined
	};
};

export const renderMermaidSvg = async (params: {
	code: string;
	id: string;
	isDark: boolean;
	themeId: MermaidThemeId;
}) => {
	const { code, id, isDark, themeId } = params;
	const mermaidModule = await import('mermaid');
	const mermaid = mermaidModule.default;

	mermaid.initialize(createMermaidConfig(themeId, isDark));

	if (await mermaid.parse(code)) {
		const { svg } = await mermaid.render(id, code);
		return svg;
	}

	return '';
};

export const getEditorChromeTheme = async (themeId: string, isDark: boolean) => {
	const palette = getPalette(isDark);
	const surface =
		normalizeHighlighterTheme(themeId) === DEFAULT_HIGHLIGHTER_THEME
			? {
					background: palette.background,
					foreground: palette.primaryText
				}
			: await getShikiSurfaceColors(themeId, isDark).catch(() => FALLBACK_SURFACE);

	return {
		caret: surface.foreground,
		fontFamily: MONO_FONT_FAMILY,
		gutterForeground: isDark ? '#9ca3af' : '#6b7280',
		lineHighlight: isDark ? 'rgba(255,255,255,0.04)' : 'rgba(15,23,42,0.04)',
		selection: isDark ? 'rgba(96,165,250,0.22)' : 'rgba(37,99,235,0.16)',
		surface
	};
};
