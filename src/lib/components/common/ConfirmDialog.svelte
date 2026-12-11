<script lang="ts">
	import DOMPurify from 'dompurify';

	import { onMount, getContext, createEventDispatcher, onDestroy, tick } from 'svelte';
	import * as FocusTrap from 'focus-trap';

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();

	import { fade } from 'svelte/transition';
	import { flyAndScale } from '$lib/utils/transitions';
	import { marked } from 'marked';
	import SensitiveInput from './SensitiveInput.svelte';

	export let title = '';
	export let message = '';

	export let cancelLabel = $i18n.t('Cancel');
	export let confirmLabel = $i18n.t('Confirm');

	export let onConfirm = () => {};
	export let acknowledgeLabel = '';
	let acknowledged = false;

	export let input = false;
	export let inputPlaceholder = '';
	export let inputValue = '';
	export let inputType = '';

	export let show = false;

	$: if (show) inputValue = '';
	$: if (!show) acknowledged = false;

	let modalElement = null;
	let mounted = false;

	let focusTrap: FocusTrap.FocusTrap | null = null;


	const handleKeyDown = (event: KeyboardEvent) => {
		if (event.key !== 'Escape' && event.key !== 'Enter') return;
		event.stopPropagation();
		if (event.key === 'Escape') {
			cancelHandler();
		}

		if (event.key === 'Enter') {
			const target = event.target;
			if (target instanceof Element && target.closest('a, button, textarea')) {
				return;
			}

			event.preventDefault();
			event.stopPropagation();
			confirmHandler();
		}
	};

	const confirmHandler = async () => {
		if (!show || (acknowledgeLabel && !acknowledged)) return;
		show = false;
		await tick();
		await onConfirm();
		dispatch('confirm', inputValue);
	};

	const cancelHandler = () => {
		show = false;
		dispatch('cancel');
	};

	onMount(() => {
		mounted = true;
	});

	$: if (mounted) {
		if (show && modalElement) {
			document.body.appendChild(modalElement);
			focusTrap = FocusTrap.createFocusTrap(modalElement);
			focusTrap.activate();

			document.body.style.overflow = 'hidden';
		} else if (modalElement) {
			focusTrap.deactivate();

			modalElement.remove();

			if (!document.querySelector('.modal')) document.body.style.overflow = 'unset';
		}
	}

	onDestroy(() => {
		if (focusTrap) {
			focusTrap.deactivate();
		}
		if (modalElement) {
			modalElement.remove();
			if (!document.querySelector('.modal')) document.body.style.overflow = 'unset';
		}
	});
</script>

{#if show}
	<!-- svelte-ignore a11y-click-events-have-key-events -->
	<!-- svelte-ignore a11y-no-static-element-interactions -->
	<div
		bind:this={modalElement}
		role="dialog"
		aria-modal="true"
		aria-label={title || $i18n.t('Confirm your action')}
		tabindex="-1"
		on:keydown={handleKeyDown}
		class="modal fixed top-0 right-0 left-0 bottom-0 bg-black/60 w-full h-screen max-h-[100dvh] flex justify-center z-99999999 overflow-hidden overscroll-contain"
		in:fade={{ duration: 10 }}
		on:mousedown={() => {
			cancelHandler();
		}}
	>
		<div
			class=" m-auto max-w-full w-[32rem] mx-2 bg-white/95 dark:bg-gray-950/95 backdrop-blur-sm rounded-4xl max-h-[100dvh] shadow-3xl border border-white dark:border-gray-900"
			in:flyAndScale
			on:mousedown={(e) => {
				e.stopPropagation();
			}}
		>
			<div class="px-[1.75rem] py-6 flex flex-col">
				<div class=" text-lg font-medium dark:text-gray-200 mb-2.5">
					{#if title !== ''}
						{title}
					{:else}
						{$i18n.t('Confirm your action')}
					{/if}
				</div>

				<slot>
					<div class=" text-sm text-gray-500 flex-1">
						{#if message !== ''}
							{@const html = DOMPurify.sanitize(marked.parse(message))}
							{@html html}
						{:else}
							{$i18n.t('This action cannot be undone. Do you wish to continue?')}
						{/if}

						{#if input}
							{#if inputType === 'password'}
								<div
									class="w-full mt-2 rounded-lg px-4 py-2 text-sm dark:text-gray-300 dark:bg-gray-900"
								>
									<SensitiveInput
										id="event-confirm-input"
										placeholder={inputPlaceholder
											? inputPlaceholder
											: $i18n.t('Enter your message')}
										bind:value={inputValue}
										required={true}
									/>
								</div>
							{:else}
								<textarea
									bind:value={inputValue}
									placeholder={inputPlaceholder ? inputPlaceholder : $i18n.t('Enter your message')}
									class="w-full mt-2 rounded-lg px-4 py-2 text-sm dark:text-gray-300 dark:bg-gray-900 outline-hidden resize-none"
									rows="3"
									required
								></textarea>
							{/if}
						{/if}
					</div>
				</slot>
				{#if acknowledgeLabel}
					<label class="mt-5 flex items-start gap-2.5 text-sm text-gray-700 dark:text-gray-200">
						<input type="checkbox" bind:checked={acknowledged} class="mt-0.5 size-4 shrink-0 rounded-sm" />
						<span>{acknowledgeLabel}</span>
					</label>
				{/if}

				<div class="mt-6 flex justify-between gap-1.5">
					<button
						class="text-sm bg-gray-100 hover:bg-gray-200 text-gray-800 dark:bg-gray-850 dark:hover:bg-gray-800 dark:text-white font-medium w-full py-2 rounded-3xl transition"
						on:click={() => {
							cancelHandler();
						}}
						type="button"
					>
						{cancelLabel}
					</button>
					<button
						class="text-sm bg-gray-900 hover:bg-gray-850 text-gray-100 dark:bg-gray-100 dark:hover:bg-white dark:text-gray-800 font-medium w-full py-2 rounded-3xl transition disabled:opacity-50 disabled:cursor-not-allowed"
						disabled={!!acknowledgeLabel && !acknowledged}
						on:click={() => {
							confirmHandler();
						}}
						type="button"
					>
						{confirmLabel}
					</button>
				</div>
			</div>
		</div>
	</div>
{/if}
