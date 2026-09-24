<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';
	import {
		getAgentModes,
		setDefaultAgentMode,
		setDefaultTerminalPermission,
		type AgentModes,
		type TerminalPermission
	} from '$lib/apis/agent-modes';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import FullAccessConfirmation from '../FullAccessConfirmation.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';

	const i18n: Writable<I18n> = getContext('i18n');
	let modes: AgentModes | null = null;
	let loading = true;
	let saving = false;
	let error = '';
	let showPermissionConfirm = false;
	let controller: AbortController | undefined;
	const permissionOptions: { value: TerminalPermission; label: string }[] = [
		{ value: 'read-only', label: 'Read-only' },
		{ value: 'workspace-write', label: 'Workspace write' },
		{ value: 'danger-full-access', label: 'Full access' }
	];

	async function loadModes() {
		controller?.abort();
		const request = new AbortController();
		controller = request;
		loading = true;
		error = '';
		try {
			const result = await getAgentModes(localStorage.token, request.signal);
			if (!request.signal.aborted) modes = result;
		} catch {
			if (!request.signal.aborted) error = $i18n.t('Failed to load modes');
		} finally {
			if (!request.signal.aborted) loading = false;
		}
	}

	async function saveDefaultMode(mode: string) {
		if (loading || saving || modes === null || mode === modes.default) return;
		saving = true;
		error = '';
		try {
			const selected = await setDefaultAgentMode(localStorage.token, mode);
			modes = { ...modes, default: selected };
			window.dispatchEvent(new CustomEvent('wangh:default-mode-changed'));
		} catch {
			error = $i18n.t('Failed to save default mode');
		} finally {
			saving = false;
		}
	}

	async function saveDefaultPermission(preset: TerminalPermission) {
		if (loading || saving || modes === null || preset === modes.default_permission) return;
		saving = true;
		error = '';
		try {
			const selected = await setDefaultTerminalPermission(localStorage.token, preset);
			modes = { ...modes, default_permission: selected };
		} catch {
			error = $i18n.t('Failed to save default terminal permissions');
		} finally {
			saving = false;
		}
	}

	onMount(() => {
		void loadModes();
		return () => controller?.abort();
	});
</script>

<FullAccessConfirmation
	bind:show={showPermissionConfirm}
	defaults
	onConfirm={() => saveDefaultPermission('danger-full-access')}
/>

<section class="conversation-defaults">
	<SettingRow hover>
		<SettingLabel id="general-default-mode" label={$i18n.t('Default mode')} />
		<SegmentedControl labelledby="general-default-mode" busy={loading || saving}>
			{#each modes?.items ?? [{ id: 'minimal', name: 'Chat' }, { id: 'standard', name: 'Work' }] as mode (mode.id)}
				<button
					type="button"
					aria-pressed={modes?.default === mode.id}
					disabled={modes === null || loading || saving}
					on:click={() => saveDefaultMode(mode.id)}>{mode.name}</button
				>
			{/each}
		</SegmentedControl>
	</SettingRow>
	<SettingRow hover>
		<SettingLabel id="general-default-permission" label={$i18n.t('Default terminal permissions')} />
		<SegmentedControl labelledby="general-default-permission" busy={loading || saving}>
			{#each permissionOptions as option (option.value)}
				<button
					type="button"
					aria-pressed={modes?.default_permission === option.value}
					disabled={modes === null || loading || saving}
					class:full-access={option.value === 'danger-full-access' &&
						modes?.default_permission === option.value}
					on:click={() => {
						if (option.value === 'danger-full-access' && modes?.default_permission !== option.value)
							showPermissionConfirm = true;
						else void saveDefaultPermission(option.value);
					}}>{$i18n.t(option.label)}</button
				>
			{/each}
		</SegmentedControl>
	</SettingRow>
	{#if error}
		<div role="alert" class="flex items-center justify-between gap-3 text-xs text-red-500">
			<span>{error}</span>
			{#if modes === null}<IconButton
					label={$i18n.t('Retry')}
					disabled={loading}
					on:click={loadModes}><ArrowPath className="size-4" /></IconButton
				>{/if}
		</div>
	{/if}
</section>

<style>
	.conversation-defaults :global(.full-access[aria-pressed='true']) {
		color: #c46b08;
	}
	:global(.dark) .conversation-defaults :global(.full-access[aria-pressed='true']) {
		color: #f1a544;
	}
</style>
