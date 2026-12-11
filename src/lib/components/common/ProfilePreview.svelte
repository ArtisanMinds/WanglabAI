<script lang="ts">
	import { LinkPreview } from 'bits-ui';
	import { getContext } from 'svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';

	const i18n = getContext('i18n');

	export let user = null;

	export let align: 'start' | 'center' | 'end' = 'center';
	export let side: 'top' | 'bottom' | 'left' | 'right' = 'right';
	export let sideOffset = 8;

	let openPreview = false;
</script>

<LinkPreview.Root openDelay={0} closeDelay={200} bind:open={openPreview}>
	<LinkPreview.Trigger class="flex items-center">
		<button
			type="button"
			class=" cursor-pointer no-underline! font-normal!"
			on:click={() => {
				openPreview = !openPreview;
			}}
		>
			<slot />
		</button>
	</LinkPreview.Trigger>

	{#if user}
		<LinkPreview.Content
			class="w-full max-w-[260px] rounded-2xl border border-gray-100 dark:border-gray-800 z-[9999] bg-white dark:bg-gray-850 dark:text-white shadow-lg transition"
			{side}
			{align}
			{sideOffset}
		>
			<div class="p-4 flex items-center gap-3">
				<img
					src={user?.profile_image_url ?? `${WEBUI_API_BASE_URL}/users/${user?.id}/profile/image`}
					alt={user?.name ?? ''}
					class="rounded-full size-10"
				/>
				<div class="flex flex-col">
					<span class="font-medium text-sm">{user?.name ?? ''}</span>
					{#if user?.email}
						<span class="text-xs text-gray-500">{user.email}</span>
					{/if}
				</div>
			</div>
		</LinkPreview.Content>
	{/if}
</LinkPreview.Root>
