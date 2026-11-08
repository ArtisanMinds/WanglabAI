<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import { toast } from 'svelte-sonner';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import {
		getSubagentModelSettings,
		updateSubagentModelSettings,
		type SubagentModelSettings
	} from '$lib/apis/agents';

	const i18n = getContext<Writable<i18nType>>('i18n');
	const EFFORT_LABELS: Record<string, string> = {
		low: 'Low',
		medium: 'Medium',
		high: 'High',
		xhigh: 'Extra high',
		max: 'Max'
	};

	let state: SubagentModelSettings | null = null;
	let saving = false;
	const controller = new AbortController();

	const MODEL_LABELS: Record<string, string> = {
		'deepseek-flash': 'deepseek-flash',
		'gpt-6.1-sol': '6.1-sol',
		'claude-sonnet-5-5': 'sonnet-5-5'
	};
	$: selected =
		state?.options.find((option) => option.id === state?.model) ?? state?.options[0] ?? null;

	onMount(async () => {
		try {
			state = await getSubagentModelSettings(localStorage.token, controller.signal);
		} catch {
			// The rows stay hidden when the agent runtime is unavailable.
		}
	});
	onDestroy(() => controller.abort());

	const save = async (model: string | null, effort: string | null) => {
		const previous = state;
		if (previous === null) return;
		const option = previous.options.find((item) => item.id === model);
		const value = {
			model,
			// A level the newly selected model does not offer reverts to its default.
			reasoning_effort:
				effort !== null && option?.reasoning_efforts.includes(effort) ? effort : null
		};
		state = { ...previous, ...value, available: true };
		saving = true;
		try {
			state = await updateSubagentModelSettings(localStorage.token, value);
		} catch {
			state = previous;
			toast.error($i18n.t('Failed to save subagent model'));
		} finally {
			saving = false;
		}
	};
</script>

{#if state !== null}
	<SettingRow hover>
		<SettingLabel id="subagent-model-label" label={$i18n.t('Subagent model')} />
		<SegmentedControl labelledby="subagent-model-label" busy={saving}>
			{#each state.options as option (option.id)}
				<button
					type="button"
					aria-pressed={selected?.id === option.id}
					title={option.name}
					disabled={saving}
					on:click={() => save(option.id, state?.reasoning_effort ?? null)}
					>{MODEL_LABELS[option.id] ?? option.name}</button
				>
			{/each}
		</SegmentedControl>
	</SettingRow>
	{#if state.reasoning_effort !== null && selected !== null}
		<SettingRow hover>
			<SettingLabel id="subagent-effort-label" label={$i18n.t('Thinking level')} />
			<SegmentedControl labelledby="subagent-effort-label" busy={saving}>
				<button
					type="button"
					aria-pressed={false}
					disabled={saving}
					on:click={() => save(state?.model ?? null, null)}>{$i18n.t('Automatic')}</button
				>
				<button type="button" aria-pressed={true} disabled={saving}
					>{$i18n.t(EFFORT_LABELS[state.reasoning_effort] ?? state.reasoning_effort)}</button
				>
			</SegmentedControl>
		</SettingRow>
	{/if}
{/if}
