// See https://kit.svelte.dev/docs/types#app
// for information about these interfaces
declare module 'svelte' {
	// Svelte's unparameterized getContext defaults to unknown. The application
	// installs one shared i18next store, so give that well-known context key its
	// concrete store type without weakening other context lookups.
	export function getContext(key: 'i18n'): typeof import('$lib/i18n').default;
}

declare global {
	const APP_VERSION: string;
	const APP_BUILD_HASH: string;

	interface Window {
		electronAPI?: {
			load(page: 'home'): void;
			send(message: { type: 'app:info' | 'app:data' }): Promise<unknown>;
		};
	}

	namespace App {
		interface PageState { writingHistoryId?: string; writingHistoryFromEditor?: boolean }
		// interface Error {}
		// interface Locals {}
		// interface PageData {}
		// interface Platform {}
	}
}

export {};
