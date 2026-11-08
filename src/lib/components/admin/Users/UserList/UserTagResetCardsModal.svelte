<script lang="ts">
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';

	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import {
		grantResetCardsByUserTag,
		previewUserTag,
		setResetCardPolicyByUserTag
	} from '$lib/apis/subscriptions';

	const i18n = getContext<any>('i18n');

	export let show = false;
	export let onDone: () => void = () => {};

	type Action = 'grant' | 'policy';
	const MAX_GRANT = 1000;
	const MAX_PER_PERIOD = 100;

	let tag = '';
	let action: Action = 'grant';
	let count = 1;
	let perPeriod = 1;

	let preview: any = null;
	let previewTag = '';
	let loading = false;
	let confirming = false;
	let skippedAfterGrant: any[] = [];
	$: if (tag.trim() !== previewTag) confirming = false;

	const runPreview = async () => {
		const value = tag.trim();
		if (!value || loading) return;
		loading = true;
		preview = await previewUserTag(localStorage.token, value).catch((error) => {
			toast.error(`${error}`);
			return null;
		});
		previewTag = preview ? value : '';
		confirming = false;
		skippedAfterGrant = [];
		loading = false;
	};

	const validationError = (): string => {
		if (!preview || previewTag !== tag.trim()) return $i18n.t('Preview the group first.');
		if (!(preview.count > 0)) return $i18n.t('No users in this group.');
		if (action === 'grant') {
			const n = Math.floor(Number(count));
			if (!(n >= 1 && n <= MAX_GRANT)) return $i18n.t('Enter a card count.');
			if (!(preview.active_count > 0)) return $i18n.t('No user in this group has an active subscription.');
		} else {
			const n = Math.floor(Number(perPeriod));
			if (!(n >= 0 && n <= MAX_PER_PERIOD)) return $i18n.t('Enter 0 to 100 cards per period.');
		}
		return '';
	};

	const confirmMessage = (): string =>
		action === 'grant'
			? $i18n.t(
					'Add {{count}} reset cards to each of the {{users}} users with an active subscription in 分组 {{tag}}? {{skipped}} users without one are skipped.',
					{
						count: Math.floor(Number(count)),
						users: preview?.active_count ?? 0,
						skipped: preview?.skipped_count ?? 0,
						tag: previewTag
					}
				)
			: $i18n.t(
					'Set {{count}} reset cards per period for the {{subs}} subscriptions in 分组 {{tag}}?',
					{ count: Math.floor(Number(perPeriod)), subs: preview?.subscribed_count ?? 0, tag: previewTag }
				);

	const submit = async () => {
		const error = validationError();
		if (error) {
			toast.error(error);
			return;
		}
		if (!confirming) {
			confirming = true;
			return;
		}
		loading = true;
		const token = localStorage.token;
		const res =
			action === 'grant'
				? await grantResetCardsByUserTag(token, {
						tag: previewTag,
						count: Math.floor(Number(count)),
						expected_users: preview.count
					}).catch((e) => {
						toast.error(`${e}`);
						return null;
					})
				: await setResetCardPolicyByUserTag(token, {
						tag: previewTag,
						reset_cards_per_period: Math.floor(Number(perPeriod)),
						expected_users: preview.count
					}).catch((e) => {
						toast.error(`${e}`);
						return null;
					});
		loading = false;
		confirming = false;
		if (!res) return;
		if (action === 'grant') {
			toast.success($i18n.t('Granted reset cards to {{users}} users', { users: res.granted_users }));
		} else {
			toast.success(
				$i18n.t('Updated {{users}} subscriptions', { users: res.updated_users })
			);
		}
		onDone();
		await runPreview();
		if (action === 'grant') skippedAfterGrant = res.skipped_users ?? [];
	};
</script>

<Modal size="md" bind:show>
	<div class="px-5 pt-4 pb-4 dark:text-gray-200 text-sm">
		<div class="flex items-center justify-between mb-3">
			<div class="text-lg font-medium">{$i18n.t('Reset cards by group')}</div>
			<button
				type="button"
				class="text-gray-500 hover:text-gray-800 dark:hover:text-gray-100"
				aria-label={$i18n.t('Close')}
				on:click={() => (show = false)}
			>
				<XMark className="size-5" />
			</button>
		</div>

		<div class="text-xs text-gray-500 mb-1">{$i18n.t('User Tags')}</div>
		<div class="flex items-center gap-2">
			<input
				class="flex-1 text-sm bg-transparent outline-hidden border-b border-gray-200 dark:border-gray-700 py-1"
				type="text"
				maxlength="200"
				bind:value={tag}
				placeholder={$i18n.t('Enter user tags')}
				on:keydown={(e) => {
					if (e.key === 'Enter') runPreview();
				}}
			/>
			<button
				type="button"
				class="px-3 py-1 text-xs rounded-full bg-gray-100 hover:bg-gray-200 dark:bg-gray-850 dark:hover:bg-gray-800 transition disabled:opacity-50"
				disabled={loading || !tag.trim()}
				on:click={runPreview}
			>
				{$i18n.t('Preview')}
			</button>
		</div>

		{#if preview && previewTag === tag.trim()}
			<div class="mt-3 text-xs text-gray-600 dark:text-gray-300">
				{$i18n.t('{{count}} users matched, {{subs}} with a subscription ({{active}} active)', {
					count: preview.count,
					subs: preview.subscribed_count,
					active: preview.active_count
				})}
			</div>
			{#if preview.users.length > 0}
				<div
					class="mt-1 max-h-40 overflow-y-auto rounded-lg border border-gray-100 dark:border-gray-850 px-2 py-1 space-y-0.5"
				>
					{#each preview.users as item (item.id)}
						<div class="flex items-baseline justify-between gap-2 text-xs">
							<span class="truncate text-gray-800 dark:text-gray-200">
								{item.name}
								<span class="text-gray-400">{item.email}</span>
							</span>
							<span class="shrink-0 text-gray-400">
								{item.subscription_status === 'active'
									? $i18n.t('Subscription Active')
									: item.subscription_status === 'expired'
										? $i18n.t('Subscription Expired')
										: $i18n.t('Subscription None')}
								{#if item.reset_cards_per_period !== null}
									· {$i18n.t('Reset cards per period')} {item.reset_cards_per_period}
								{/if}
							</span>
						</div>
					{/each}
				</div>
				{#if preview.truncated}
					<div class="text-[11px] text-gray-400 mt-1">
						{$i18n.t('Showing the first {{count}}', { count: preview.users.length })}
					</div>
				{/if}
			{/if}
			{#if action === 'grant' && preview.skipped_count > 0}
				<div class="mt-2 text-[11px] text-amber-700 dark:text-amber-300">
					{$i18n.t('Skipped (no active subscription): {{names}}', {
						names: preview.skipped_users.map((item) => item.name || item.email).join('、')
					})}{preview.skipped_count > preview.skipped_users.length ? ' …' : ''}
				</div>
			{/if}
		{/if}

		<div class="mt-4 flex items-center gap-2 text-xs select-none">
			{#each ['grant', 'policy'] as item, index (item)}
				{#if index > 0}<span class="text-gray-300 dark:text-gray-700">·</span>{/if}
				<button
					type="button"
					class="px-0.5 py-0.5 transition-colors {action === item
						? 'text-gray-900 dark:text-gray-100 font-medium'
						: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
					on:click={() => {
						action = item === 'grant' ? 'grant' : 'policy';
						confirming = false;
					}}
				>
					{item === 'grant' ? $i18n.t('Grant reset cards') : $i18n.t('Reset cards per period')}
				</button>
			{/each}
		</div>

		<div class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-gray-500">
			{#if action === 'grant'}
				<label class="flex items-center gap-1">
					<span>{$i18n.t('Grant')}</span>
					<input
						class="w-14 text-center bg-transparent outline-hidden border-b border-gray-200 dark:border-gray-700 text-gray-900 dark:text-gray-100"
						type="number"
						min="1"
						max={MAX_GRANT}
						step="1"
						bind:value={count}
						on:input={() => (confirming = false)}
					/>
					<span>{$i18n.t('cards')}</span>
				</label>
			{:else}
				<label class="flex items-center gap-1">
					<span>{$i18n.t('Reset cards per period')}</span>
					<input
						class="w-14 text-center bg-transparent outline-hidden border-b border-gray-200 dark:border-gray-700 text-gray-900 dark:text-gray-100"
						type="number"
						min="0"
						max={MAX_PER_PERIOD}
						step="1"
						bind:value={perPeriod}
						on:input={() => (confirming = false)}
					/>
				</label>
			{/if}
		</div>

		{#if skippedAfterGrant.length > 0}
			<div class="mt-3 text-xs text-gray-600 dark:text-gray-300">
				{$i18n.t('Skipped (no active subscription): {{names}}', {
					names: skippedAfterGrant.map((item) => item.name || item.email).join('、')
				})}
			</div>
		{/if}

		{#if confirming}
			<div
				class="mt-3 rounded-lg bg-amber-50 dark:bg-amber-900/20 text-amber-800 dark:text-amber-200 text-xs px-3 py-2"
			>
				{confirmMessage()}
			</div>
		{/if}

		<div class="mt-4 flex justify-end gap-2">
			<button
				type="button"
				class="px-3 py-1.5 text-sm rounded-full bg-gray-100 hover:bg-gray-200 dark:bg-gray-850 dark:hover:bg-gray-800 transition"
				on:click={() => (confirming ? (confirming = false) : (show = false))}
			>
				{$i18n.t('Cancel')}
			</button>
			<button
				type="button"
				class="px-3 py-1.5 text-sm rounded-full bg-black text-white hover:bg-black/90 dark:bg-white dark:text-black dark:hover:bg-white/90 transition disabled:opacity-50 flex items-center gap-1.5"
				disabled={loading}
				on:click={submit}
			>
				{#if loading}<Spinner className="size-3" />{/if}
				{confirming ? $i18n.t('Confirm') : $i18n.t('Apply')}
			</button>
		</div>
	</div>
</Modal>
