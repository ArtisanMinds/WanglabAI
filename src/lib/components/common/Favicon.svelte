<script lang="ts">
	import GlobeAlt from '$lib/components/icons/GlobeAlt.svelte';

	export let url = '';
	export let faviconUrl = '';
	export let alt = 'favicon';
	export let className = 'size-4';

	let sources: string[] = [];
	let sourceIndex = 0;
	let failed = true;
	let currentSource = '';

	const getFaviconSources = (sourceUrl: string, providedFavicon: string) => {
		const candidates = providedFavicon ? [providedFavicon] : [];

		try {
			const parsedUrl = new URL(sourceUrl);
			if (!['http:', 'https:'].includes(parsedUrl.protocol)) {
				return candidates;
			}

			const hostname = encodeURIComponent(parsedUrl.hostname);
			candidates.push(
				`${parsedUrl.origin}/favicon.ico`,
				`https://icons.duckduckgo.com/ip3/${hostname}.ico`,
				`https://www.google.com/s2/favicons?sz=32&domain=${hostname}`
			);
		} catch {
			return candidates;
		}

		return [...new Set(candidates)];
	};

	$: {
		sources = getFaviconSources(url, faviconUrl);
		sourceIndex = 0;
		failed = sources.length === 0;
	}

	$: currentSource = sources[sourceIndex] ?? '';

	const handleError = () => {
		if (sourceIndex < sources.length - 1) {
			sourceIndex += 1;
		} else {
			failed = true;
		}
	};
</script>

<div
	class="relative flex shrink-0 items-center justify-center overflow-hidden text-gray-400 dark:text-gray-500 {className}"
>
	<GlobeAlt className="size-[85%]" strokeWidth="1.75" />
	{#if !failed && currentSource}
		<img
			src={currentSource}
			{alt}
			class="absolute inset-0 size-full object-contain"
			draggable="false"
			referrerpolicy="no-referrer"
			on:error={handleError}
		/>
	{/if}
</div>
