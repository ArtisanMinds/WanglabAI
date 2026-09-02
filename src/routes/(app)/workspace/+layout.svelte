<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import { WEBUI_NAME, showSidebar, user, mobile } from '$lib/stores';
	import { page } from '$app/stores';
	import { goto } from '$app/navigation';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Sidebar from '$lib/components/icons/Sidebar.svelte';

	const i18n = getContext('i18n');

	let loaded = false;
	$: modelsManager = $page.url.pathname.startsWith('/workspace/models');

	onMount(async () => {
		if ($page.url.pathname === '/workspace') {
			await goto(
				$user?.role === 'admin' || $user?.permissions?.workspace?.models
					? '/workspace/models'
					: '/'
			);
			return;
		}
		if (!modelsManager || ($user?.role !== 'admin' && !$user?.permissions?.workspace?.models)) {
			await goto('/');
			return;
		}

		loaded = true;
	});
</script>

<svelte:head>
	<title>
			{$i18n.t('Models')} • {$WEBUI_NAME}
	</title>
</svelte:head>

{#if loaded}
	<div
		class="relative flex h-screen max-h-[100dvh] min-w-0 flex-1 flex-col transition-width duration-200 ease-in-out {$showSidebar
			? 'md:max-w-[calc(100%-var(--sidebar-width))]'
			: ''} max-w-full"
	>
		{#if modelsManager || $mobile}
			<nav class="px-2.5 pt-1.5 backdrop-blur-xl drag-region select-none">
				<div class=" flex items-center gap-1">
					{#if $mobile}
						<div class="{$showSidebar ? 'md:hidden' : ''} self-center flex flex-none items-center">
							<Tooltip
								content={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
								interactive={true}
							>
								<button
									id="sidebar-toggle-button"
									class=" cursor-pointer flex rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850 transition cursor-"
									aria-label={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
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

					{#if modelsManager}
						<div>
							<div
								class="flex gap-1 scrollbar-none overflow-x-auto w-fit text-center text-sm font-medium rounded-full bg-transparent py-1 touch-auto pointer-events-auto"
							>
								{#if $user?.role === 'admin' || $user?.permissions?.workspace?.models}
									<a
										draggable="false"
										aria-current={$page.url.pathname.includes('/workspace/models') ? 'page' : null}
										class="min-w-fit p-1.5 {$page.url.pathname.includes('/workspace/models')
											? ''
											: 'text-gray-300 dark:text-gray-600 hover:text-gray-700 dark:hover:text-white'} transition select-none"
										href="/workspace/models">{$i18n.t('Models')}</a
									>
								{/if}
							</div>
						</div>
					{/if}
				</div>
			</nav>
		{/if}

			<div
				class="min-h-0 min-w-0 flex-1 max-h-full overflow-y-auto pb-1 px-3 md:px-[18px]"
			id="workspace-container"
		>
			<slot />
		</div>
	</div>
{/if}
