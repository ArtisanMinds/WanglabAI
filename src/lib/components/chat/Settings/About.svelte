<script lang="ts">
	import DOMPurify from 'dompurify';

	import { getChangelog } from '$lib/apis';
	import { WEBUI_NAME } from '$lib/stores';
	import { getContext, onMount } from 'svelte';

	const i18n = getContext('i18n');

	let changelog = null;

	onMount(async () => {
		changelog = await getChangelog().catch(() => null);
	});
</script>

<div id="tab-about" class="flex flex-col h-full justify-between space-y-3 text-sm mb-6">
	<div class="space-y-3 overflow-y-scroll max-h-[28rem] md:max-h-full">
		<div>
			<div class="mb-2.5 text-sm font-medium flex space-x-2 items-center">
				<div>{$WEBUI_NAME}</div>
			</div>
		</div>

		<hr class="border-gray-100/30 dark:border-gray-850/30" />

		<div>
			<div class="mb-2.5 text-sm font-medium flex space-x-2 items-center">
				<div>{$i18n.t('Release Notes')}</div>
			</div>

			{#if changelog}
				<div class="space-y-3 text-xs text-gray-700 dark:text-gray-200">
					{#each Object.keys(changelog) as version (version)}
						<div class="rounded-xl border border-gray-100 dark:border-gray-850/40 p-3">
							<div class="font-semibold text-sm mb-2">v{version} - {changelog[version].date}</div>

							{#each Object.keys(changelog[version]).filter((section) => section !== 'date') as section (section)}
								<div class="w-full">
									<div
										class="font-semibold uppercase text-[0.7rem] {section === 'added'
											? 'bg-blue-500/20 text-blue-700 dark:text-blue-200'
											: section === 'fixed'
												? 'bg-green-500/20 text-green-700 dark:text-green-200'
												: section === 'changed'
													? 'bg-yellow-500/20 text-yellow-700 dark:text-yellow-200'
													: section === 'removed'
														? 'bg-red-500/20 text-red-700 dark:text-red-200'
														: ''} w-fit rounded-xl px-2 my-2"
									>
										{section}
									</div>

									<div class="px-1.5 markdown-prose-sm !list-none !w-full !max-w-none">
										{#each changelog[version][section] as entry}
											<div class="my-1.5">
												{@html DOMPurify.sanitize(entry?.raw)}
											</div>
										{/each}
									</div>
								</div>
							{/each}
						</div>
					{/each}
				</div>
			{:else}
				<div class="text-xs text-gray-500">{$i18n.t('Loading...')}</div>
			{/if}
		</div>
	</div>
</div>
