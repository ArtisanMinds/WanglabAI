<script lang="ts">
	import { DropdownMenu } from 'bits-ui';
	import { getContext } from 'svelte';
	import { flyAndScale } from '$lib/utils/transitions';

	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Camera from '$lib/components/icons/Camera.svelte';
	import Clip from '$lib/components/icons/Clip.svelte';

	const i18n = getContext('i18n');

	export let files = [];

	export let selectedModels: string[] = [];
	export let fileUploadCapableModels: string[] = [];

	export let screenCaptureHandler: Function;
	export let uploadFilesHandler: Function;
	export let inputFilesHandler: Function;

	export let onClose: Function;

	let show = false;

	let fileUploadEnabled = true;
	$: fileUploadEnabled = fileUploadCapableModels.length === selectedModels.length;

	let imageUploadEnabled = true;
	$: imageUploadEnabled = fileUploadEnabled && selectedModels.length > 0;

	let pickerUploadEnabled = true;
	$: pickerUploadEnabled = fileUploadEnabled || imageUploadEnabled;

	$: if (!pickerUploadEnabled && files.length > 0) {
		files = [];
	}

	const getUploadFilesTooltip = () => {
		if (pickerUploadEnabled) {
			return '';
		}

		if (fileUploadCapableModels.length !== selectedModels.length) {
			return $i18n.t('Model(s) do not support file upload');
		}

		return $i18n.t('Please select a model first.');
	};

	const getImageUploadTooltip = () => {
		if (imageUploadEnabled) {
			return '';
		}

		return $i18n.t('Please select a model first.');
	};

	const detectMobile = () => {
		const userAgent = navigator.userAgent || navigator.vendor || (window as Window & { opera?: string }).opera;
		return /android|iphone|ipad|ipod|windows phone/i.test(userAgent);
	};

	const handleFileChange = (event) => {
		const inputFiles = Array.from(event.target?.files);
		if (inputFiles && inputFiles.length > 0) {
			console.log(inputFiles);
			inputFilesHandler(inputFiles);
		}
	};
</script>

<!-- Hidden file input used to open the camera on mobile -->
<input
	id="camera-input"
	type="file"
	accept="image/*"
	capture="environment"
	on:change={handleFileChange}
	style="display: none;"
/>

<Dropdown
	bind:show
	on:change={(e) => {
		if (e.detail === false) {
			onClose();
		}
	}}
>
	<Tooltip content={$i18n.t('More')}>
		<slot />
	</Tooltip>

	<div slot="content">
		<DropdownMenu.Content
			class="w-full max-w-70 rounded-2xl px-1 py-1  border border-gray-100  dark:border-gray-800 z-50 bg-white dark:bg-gray-850 dark:text-white shadow-lg max-h-72 overflow-y-auto overflow-x-hidden scrollbar-thin transition"
			sideOffset={4}
			alignOffset={-6}
			side="bottom"
			align="start"
			transition={flyAndScale}
		>
			<div>
				<Tooltip content={getUploadFilesTooltip()} className="w-full">
						<DropdownMenu.Item
							class="flex gap-2 items-center px-3 py-1.5 text-sm select-none cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800/50 rounded-xl {!pickerUploadEnabled
								? 'opacity-50'
								: ''}"
							on:click={() => {
								if (pickerUploadEnabled) {
									uploadFilesHandler();
								}
							}}
						>
							<Clip />
							<div class="line-clamp-1">{$i18n.t('Upload Files')}</div>
						</DropdownMenu.Item>
				</Tooltip>

				<Tooltip content={getImageUploadTooltip()} className="w-full">
						<DropdownMenu.Item
							class="flex gap-2 items-center px-3 py-1.5 text-sm select-none cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800/50  rounded-xl {!imageUploadEnabled
								? 'opacity-50'
								: ''}"
							on:click={() => {
								if (imageUploadEnabled) {
									if (!detectMobile()) {
										screenCaptureHandler();
									} else {
										const cameraInputElement = document.getElementById('camera-input');

										if (cameraInputElement) {
											cameraInputElement.click();
										}
									}
								}
							}}
						>
							<Camera />
							<div class=" line-clamp-1">{$i18n.t('Capture')}</div>
						</DropdownMenu.Item>
				</Tooltip>
			</div>
		</DropdownMenu.Content>
	</div>
</Dropdown>
