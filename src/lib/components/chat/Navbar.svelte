<script lang="ts">
	import { getContext } from 'svelte';
	import { page } from '$app/stores';

	import { banners, config, mobile, showArchivedChats, showSidebar, user } from '$lib/stores';

	import Tooltip from '../common/Tooltip.svelte';
	import IconButton from '../common/IconButton.svelte';
	import UserMenu from '$lib/components/layout/Sidebar/UserMenu.svelte';
	import Banner from '../common/Banner.svelte';
	import Sidebar from '../icons/Sidebar.svelte';

	import ChatPlus from '../icons/ChatPlus.svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';

	const i18n = getContext('i18n');

	export let initNewChat: Function;
	export let chat;
	export let showDshUtilities = false;
	export let overlay = true;
	export let onOpenDshPanel: (panel: 'sidebar') => void = () => {};

	let closedBannerIds = [];
</script>

<button
	id="new-chat-button"
	class="hidden"
	type="button"
	on:click={() => {
		initNewChat();
	}}
	aria-label={$i18n.t('New Chat')}
></button>

<nav
	class:dsh-overlay={overlay && chat?.chat?.wangh_surface === 'dsh'}
	class="sticky top-0 z-30 w-full {chat?.id ? 'pt-0.5 pb-1' : 'pt-1 pb-1'} {overlay &&
	!showDshUtilities
		? '-mb-12'
		: 'shrink-0'} flex flex-col items-center drag-region"
>
	<div class="flex w-full items-center pl-1.5 pr-1">
		<div
			id="navbar-bg-gradient-to-b"
			class="{chat?.id
				? 'visible'
				: 'invisible'} bg-linear-to-b via-40% to-97% from-white/90 via-white/50 to-transparent dark:from-gray-900/90 dark:via-gray-900/50 dark:to-transparent pointer-events-none absolute inset-0 -bottom-10 z-[-1]"
		></div>

		<div class="mx-auto flex w-full max-w-full bg-transparent px-1.5 pt-0.5 md:px-2">
			<div class="flex w-full max-w-full min-w-0 flex-nowrap items-center">
				{#if $mobile && !$showSidebar && !showDshUtilities}
					<div
						class="dsh-navbar-sidebar -translate-x-0.5 mr-1 mt-1 self-start flex flex-none items-center text-gray-600 dark:text-gray-400"
					>
						<Tooltip content={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}>
							<button
								class=" cursor-pointer flex rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850 transition"
								aria-label={$i18n.t('Open Sidebar')}
								on:click={() => {
									showSidebar.set(!$showSidebar);
								}}
							>
								<div class=" self-center p-1.5">
									<Sidebar />
								</div>
							</button>
						</Tooltip>
					</div>
				{/if}

				<div class="min-w-0 flex-1"></div>

				<div
					class="dsh-navbar-actions flex flex-none flex-nowrap items-center gap-0.5 self-start text-gray-600 dark:text-gray-400"
				>
					{#if showDshUtilities}
						<IconButton
							label={$i18n.t('Toggle Sidebar')}
							className="dsh-panel-control"
							on:click={() => onOpenDshPanel('sidebar')}
						>
							<Sidebar className="size-[15px] -scale-x-100" />
						</IconButton>
					{/if}

					{#if $mobile && !$showSidebar && showDshUtilities}
						<div
							class="dsh-navbar-sidebar -translate-x-0.5 mr-1 mt-1 self-start flex flex-none items-center text-gray-600 dark:text-gray-400"
						>
							<Tooltip content={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}>
								<button
									class=" cursor-pointer flex rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850 transition"
									aria-label={$i18n.t('Open Sidebar')}
									on:click={() => {
										showSidebar.set(!$showSidebar);
									}}
								>
									<div class=" self-center p-1.5">
										<Sidebar />
									</div>
								</button>
							</Tooltip>
						</div>
					{/if}

					{#if $mobile && chat && chat.id}
						<Tooltip content={$i18n.t('New Chat')}>
							<button
								class=" flex {$showSidebar
									? 'md:hidden'
									: ''} cursor-pointer px-2 py-2 rounded-xl text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-850 transition"
								on:click={() => {
									initNewChat();
								}}
								aria-label={$i18n.t('New Chat')}
							>
								<div class=" m-auto self-center">
									<ChatPlus className=" size-4.5" strokeWidth="1.5" />
								</div>
							</button>
						</Tooltip>
					{/if}

					{#if $user !== undefined && $user !== null}
						<UserMenu
							className="max-w-[240px]"
							role={$user?.role}
							help={true}
							on:show={(e) => {
								if (e.detail === 'archived-chat') {
									showArchivedChats.set(true);
								}
							}}
						>
							<div
								class="select-none flex rounded-xl p-1.5 w-full hover:bg-gray-50 dark:hover:bg-gray-850 transition"
							>
								<div class=" self-center">
									<span class="sr-only">{$i18n.t('User menu')}</span>
									<img
										src={`${WEBUI_API_BASE_URL}/users/${$user?.id}/profile/image`}
										class="size-6 object-cover rounded-full"
										alt=""
										draggable="false"
									/>
								</div>
							</div>
						</UserMenu>
					{/if}
				</div>
			</div>
		</div>
	</div>

	<div class="navbar-banners absolute top-[100%] left-0 right-0 h-fit">
		{#if $page.url.pathname === '/' && ($banners.length > 0 || ($config?.license_metadata?.type ?? null) === 'trial' || (($config?.license_metadata?.seats ?? null) !== null && ($config?.user_count ?? 0) > $config?.license_metadata?.seats))}
			<div class=" w-full z-30">
				<div class=" flex flex-col gap-1 w-full">
					{#if ($config?.license_metadata?.type ?? null) === 'trial'}
						<Banner
							banner={{
								id: 'trial-license',
								type: 'info',
								title: 'Trial License',
								content: $i18n.t(
									'You are currently using a trial license. Please contact support to upgrade your license.'
								),
								timestamp: 0
							}}
						/>
					{/if}

					{#if ($config?.license_metadata?.seats ?? null) !== null && ($config?.user_count ?? 0) > $config?.license_metadata?.seats}
						<Banner
							banner={{
								id: 'license-seat-limit',
								type: 'error',
								title: 'License Error',
								content: $i18n.t(
									'Exceeded the number of seats in your license. Please contact support to increase the number of seats.'
								),
								timestamp: 0
							}}
						/>
					{/if}

					{#each $banners.filter((b) => ![...JSON.parse(localStorage.getItem('dismissedBannerIds') ?? '[]'), ...closedBannerIds].includes(b.id)) as banner (banner.id)}
						<Banner
							{banner}
							on:dismiss={(e) => {
								const bannerId = e.detail;

								if (banner.dismissible) {
									localStorage.setItem(
										'dismissedBannerIds',
										JSON.stringify(
											[
												bannerId,
												...JSON.parse(localStorage.getItem('dismissedBannerIds') ?? '[]')
											].filter((id) => $banners.find((b) => b.id === id))
										)
									);
								} else {
									closedBannerIds = [...closedBannerIds, bannerId];
								}
							}}
						/>
					{/each}
				</div>
			</div>
		{/if}
	</div>
</nav>

<style>
	/* The frame keeps its header in flow; empty host chrome passes clicks through. */
	.dsh-overlay {
		position: absolute;
		inset-inline: 0;
		pointer-events: none;
	}

	.dsh-overlay #navbar-bg-gradient-to-b {
		display: none;
	}

	.dsh-overlay .dsh-navbar-sidebar {
		order: 0;
		pointer-events: auto;
	}

	.dsh-overlay .dsh-navbar-actions {
		order: 2;
		pointer-events: auto;
		/* The native strip's 28px controls are centered at y=24px. */
		transform: translateY(2px);
		--dsh-control-ink: var(--dsw-alias-label-primary, rgb(15 17 21));
		--dsh-control-base: var(--dsw-alias-bg-base, #fff);
		--dsh-control-hover: var(--dsw-alias-interactive-bg-hover, rgb(38 49 72 / 6%));
	}

	.dsh-overlay :global(.dsh-panel-control) {
		box-sizing: border-box;
		width: 28px;
		height: 28px;
		padding: 6px;
		border-radius: 8px;
		color: color-mix(in srgb, var(--dsh-control-ink) 50%, var(--dsh-control-base));
		background: transparent;
	}

	.dsh-overlay :global(.dsh-panel-control:hover),
	.dsh-overlay :global(.dsh-panel-control:focus-visible) {
		color: var(--dsh-control-ink);
		background: var(--dsh-control-hover);
	}

	:global(.dark) .dsh-overlay .dsh-navbar-actions {
		--dsh-control-ink: var(--dsw-alias-label-primary, rgb(249 250 251));
		--dsh-control-base: var(--dsw-alias-bg-base, rgb(21 21 23));
		--dsh-control-hover: var(--dsw-alias-interactive-bg-hover, rgb(255 255 255 / 8%));
	}

	.dsh-overlay .navbar-banners {
		pointer-events: auto;
	}
</style>
