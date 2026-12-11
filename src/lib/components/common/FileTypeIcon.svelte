<script lang="ts">
	import { fileGlyphs } from '$lib/utils/file-icons';
	import { classifyFileType } from '../../../../wangh/dsh/packages/client/ui-primitives/src/client/file-type-classification';
	import { isCodeFileType } from '../../../../wangh/dsh/packages/client/ui-primitives/src/client/code-file-types';
	import { CODE_FILE_ARTWORK, CODE_FILE_ICON_ID_TOKEN } from '../../../../wangh/dsh/packages/client/ui-primitives/src/client/code-file-icon-artwork';
	import { TRADITIONAL_FILE_ARTWORK } from '../../../../wangh/dsh/packages/client/ui-primitives/src/client/traditional-file-artwork';
	import css from '../../../../wangh/dsh/packages/client/ui-primitives/src/client/FileTypeIcon.module.css';

	let { name = '', directory = false, className = 'size-5' } = $props<{
		name?: string;
		directory?: boolean;
		className?: string;
	}>();
	const componentId = $props.id();
	const instanceId = `dsh-code-icon-${componentId}`;
	const kind = $derived(classifyFileType(name));
	const code = $derived(isCodeFileType(kind));
	const glyph = $derived(directory ? fileGlyphs.folder : isCodeFileType(kind)
		? { viewBox: '0 0 20 20', body: CODE_FILE_ARTWORK[kind].replaceAll(CODE_FILE_ICON_ID_TOKEN, instanceId) }
		: TRADITIONAL_FILE_ARTWORK[kind]);
	const classes = $derived(['shrink-0', className, !directory && !code && css.icon, !directory && !code && css[kind]].filter(Boolean).join(' '));
</script>

<svg class={classes} viewBox={glyph.viewBox} fill={directory || !code ? 'none' : undefined} aria-hidden="true">
	{@html glyph.body}
</svg>
