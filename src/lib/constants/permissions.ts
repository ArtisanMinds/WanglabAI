export const DEFAULT_PERMISSIONS = {
	workspace: {
		models: false,
		models_import: false,
		models_export: false
	},
	sharing: {
		models: false,
		public_models: false
	},
	access_grants: {
		allow_users: true
	},
	chat: {
		controls: true,
		params: true,
		delete: true,
		delete_message: true,
		regenerate_response: true,
		edit: true,
		share: true,
		export: true,
		multiple_models: true
	},
	features: {
		api_keys: false,
		folders: true
	},
	settings: {
		interface: true
	}
} as const;
