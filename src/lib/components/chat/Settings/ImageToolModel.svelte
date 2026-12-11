<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import { toast } from 'svelte-sonner';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import {
		getImageToolSettings,
		updateImageToolSettings,
		type ImageResolution,
		type ImageToolSettings
	} from '$lib/apis/agents';
	import { clampImageResolution } from '$lib/utils/imageToolSettings';

	const i18n = getContext<Writable<i18nType>>('i18n');
	const MODEL_LABELS: Record<string, string> = {
		'gpt-image-2.5-flare': 'image-2.5',
		'gpt-image-2.6-flare': 'image-2.6',
		'nano-banana-2.1': 'banana-2.1',
		'nano-banana-3': 'banana-3'
	};
	const MODEL_ORDER = Object.keys(MODEL_LABELS);
	const RESOLUTIONS: ImageResolution[] = ['1K', '2K', '4K'];

	let state: ImageToolSettings | null = null;
	let saving = false;
	const controller = new AbortController();

	$: selected = state?.options.find((option) => option.id === state?.model) ?? null;
	// An unset or unavailable model runs on the default, so offer its resolutions.
	$: effective =
		selected ?? state?.options.find((option) => option.id === state?.default_model) ?? null;
	$: options = [...(state?.options ?? [])].sort(
		(a, b) => MODEL_ORDER.indexOf(a.id) - MODEL_ORDER.indexOf(b.id)
	);
	$: selectedResolution = clampImageResolution(state?.resolution ?? '1K', effective?.resolutions ?? ['1K']);

	onMount(async () => {
		try {
			state = await getImageToolSettings(localStorage.token, controller.signal);
		} catch {
			// The rows stay hidden when the agent runtime is unavailable.
		}
	});
	onDestroy(() => controller.abort());

	const save = async (model: string | null, resolution: ImageResolution) => {
		const previous = state;
		if (previous === null) return;
		const option =
			previous.options.find((item) => item.id === model) ??
			previous.options.find((item) => item.id === previous.default_model);
		// A resolution the newly selected model does not offer drops to the nearest lower one.
		const value = {
			model,
			resolution: clampImageResolution(resolution, option?.resolutions ?? ['1K'])
		};
		state = { ...previous, ...value, available: true };
		saving = true;
		try {
			state = await updateImageToolSettings(localStorage.token, value);
		} catch {
			state = previous;
			toast.error($i18n.t('Failed to save image generation settings'));
		} finally {
			saving = false;
		}
	};
</script>

{#if state !== null}
	<SettingRow hover>
		<SettingLabel id="image-tool-model-label" label={$i18n.t('Image generation model')} />
		<SegmentedControl labelledby="image-tool-model-label" busy={saving}>
			{#each options as option (option.id)}
				<button
					type="button"
					aria-pressed={effective?.id === option.id}
					title={option.name}
					disabled={saving}
					on:click={() => save(option.id, state?.resolution ?? '1K')}
					>{MODEL_LABELS[option.id] ?? option.name}</button
				>
			{/each}
		</SegmentedControl>
	</SettingRow>
	{#if state.options.length > 0}
		<SettingRow hover>
			<SettingLabel id="image-tool-resolution-label" label={$i18n.t('Default resolution')} />
			<SegmentedControl labelledby="image-tool-resolution-label" busy={saving}>
				{#each RESOLUTIONS as resolution (resolution)}
					<button
						type="button"
						aria-pressed={selectedResolution === resolution}
						disabled={saving || !(effective?.resolutions ?? ['1K']).includes(resolution)}
						on:click={() => save(effective?.id ?? null, resolution)}>{resolution}</button
					>
				{/each}
			</SegmentedControl>
		</SettingRow>
	{/if}
{/if}
