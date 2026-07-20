<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { getRAGConfig, updateRAGConfig } from '$lib/apis/retrieval';
	import Textarea from '$lib/components/common/Textarea.svelte';

	const i18n = getContext('i18n');
	export let saveHandler: Function;

	let config: any = null;
	let mineruParams = '{}';
	let allowedExtensions = '';

	const optionalNumber = (value: unknown) => {
		if (value === '' || value === null || value === undefined) return null;
		return Number(value);
	};

	const submitHandler = async () => {
		let parsedParams;
		try {
			parsedParams = JSON.parse(mineruParams || '{}');
		} catch {
			toast.error($i18n.t('Invalid JSON format'));
			return;
		}

		try {
			config = await updateRAGConfig(localStorage.token, {
				...config,
				MINERU_PARAMS: parsedParams,
				MINERU_API_TIMEOUT: optionalNumber(config.MINERU_API_TIMEOUT) ?? 600,
				FILE_MAX_SIZE: optionalNumber(config.FILE_MAX_SIZE),
				FILE_MAX_COUNT: optionalNumber(config.FILE_MAX_COUNT),
				FILE_IMAGE_COMPRESSION_WIDTH: optionalNumber(config.FILE_IMAGE_COMPRESSION_WIDTH),
				FILE_IMAGE_COMPRESSION_HEIGHT: optionalNumber(config.FILE_IMAGE_COMPRESSION_HEIGHT),
				ALLOWED_FILE_EXTENSIONS: allowedExtensions
					.split(',')
					.map((extension) => extension.trim().replace(/^\./, ''))
					.filter(Boolean)
			});
			await saveHandler();
		} catch (error) {
			toast.error(
				typeof error === 'string'
					? error
					: error instanceof Error
						? error.message
						: $i18n.t('Failed to update settings')
			);
		}
	};

	onMount(async () => {
		config = await getRAGConfig(localStorage.token);
		if (config) {
			config.MINERU_API_TIMEOUT = optionalNumber(config.MINERU_API_TIMEOUT) ?? 600;
			mineruParams = JSON.stringify(config.MINERU_PARAMS ?? {}, null, 2);
			allowedExtensions = (config.ALLOWED_FILE_EXTENSIONS ?? []).join(',');
		}
	});
</script>

<form
	class="flex flex-col h-full justify-between space-y-3 text-sm"
	on:submit|preventDefault={submitHandler}
>
	{#if config}
		<div class="space-y-5 overflow-y-scroll scrollbar-hidden h-full">
			<section class="space-y-3">
				<div class="text-base font-medium">MinerU</div>
				<div class="text-xs text-gray-500 dark:text-gray-400">
					{$i18n.t(
						'PDF, DOCX, PPTX, XLSX and images are parsed by MinerU. Text and code files are loaded locally.'
					)}
				</div>
				<div>
					<label class="text-xs font-medium" for="mineru-url">{$i18n.t('API Base URL')}</label>
					<input
						id="mineru-url"
						class="mt-1 w-full rounded-lg py-2 px-4 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden"
						bind:value={config.MINERU_API_URL}
					/>
				</div>
				<div class="flex items-center justify-between gap-3">
					<label class="text-xs font-medium" for="mineru-timeout">{$i18n.t('Timeout')}</label>
					<input
						id="mineru-timeout"
						type="number"
						min="1"
						class="w-32 rounded-lg py-2 px-3 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden"
						bind:value={config.MINERU_API_TIMEOUT}
					/>
				</div>
				<div>
					<label class="text-xs font-medium" for="mineru-params">{$i18n.t('Parameters')}</label>
					<Textarea id="mineru-params" className="mt-1 w-full text-sm" bind:value={mineruParams} />
				</div>
			</section>

			<section class="space-y-3">
				<div class="text-base font-medium">{$i18n.t('Full Context')}</div>
				<div>
					<label class="text-xs font-medium" for="full-context-template"
						>{$i18n.t('Full Context Template')}</label
					>
					<Textarea
						id="full-context-template"
						className="mt-1 w-full text-sm min-h-40"
						bind:value={config.RAG_TEMPLATE}
					/>
				</div>
			</section>

			<section class="space-y-3">
				<div class="text-base font-medium">{$i18n.t('File Upload')}</div>
				<div>
					<label class="text-xs font-medium" for="allowed-extensions"
						>{$i18n.t('Allowed File Extensions')}</label
					>
					<input
						id="allowed-extensions"
						class="mt-1 w-full rounded-lg py-2 px-4 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden"
						placeholder="pdf,docx,pptx,xlsx,txt,md,csv"
						bind:value={allowedExtensions}
					/>
				</div>
				<div class="grid grid-cols-2 gap-3">
					<label class="text-xs">
						<span class="font-medium">{$i18n.t('Max File Size')}（M）</span>
						<input
							type="number"
							min="1"
							class="mt-1 w-full rounded-lg py-2 px-3 bg-gray-50 dark:bg-gray-850 outline-hidden"
							bind:value={config.FILE_MAX_SIZE}
						/>
					</label>
					<label class="text-xs">
						<span class="font-medium">{$i18n.t('Max File Count')}（个）</span>
						<input
							type="number"
							min="1"
							class="mt-1 w-full rounded-lg py-2 px-3 bg-gray-50 dark:bg-gray-850 outline-hidden"
							bind:value={config.FILE_MAX_COUNT}
						/>
					</label>
					<label class="text-xs">
						<span class="font-medium">{$i18n.t('Image Compression Width')}</span>
						<input
							type="number"
							min="1"
							class="mt-1 w-full rounded-lg py-2 px-3 bg-gray-50 dark:bg-gray-850 outline-hidden"
							bind:value={config.FILE_IMAGE_COMPRESSION_WIDTH}
						/>
					</label>
					<label class="text-xs">
						<span class="font-medium">{$i18n.t('Image Compression Height')}</span>
						<input
							type="number"
							min="1"
							class="mt-1 w-full rounded-lg py-2 px-3 bg-gray-50 dark:bg-gray-850 outline-hidden"
							bind:value={config.FILE_IMAGE_COMPRESSION_HEIGHT}
						/>
					</label>
				</div>
			</section>
		</div>

		<div class="pt-3 flex justify-end">
			<button
				class="px-4 py-2 text-sm bg-gray-900 text-white dark:bg-white dark:text-black rounded-full"
				type="submit"
			>
				{$i18n.t('Save')}
			</button>
		</div>
	{/if}
</form>
