/** Return a readable message for provider and HTTP errors shown in chat. */
export const readChatErrorMessage = (error: unknown, fallback: string): string => {
	const text = (value: unknown): string | null => {
		if (typeof value === 'string') {
			const trimmed = value.trim();
			return trimmed || null;
		}
		if (value instanceof Error) {
			const trimmed = value.message.trim();
			return trimmed || null;
		}
		return null;
	};

	const direct = text(error);
	if (direct) return direct;
	if (!error || typeof error !== 'object') return fallback;

	const record = error as Record<string, unknown>;
	for (const key of ['detail', 'error_message', 'message']) {
		const value = text(record[key]);
		if (value) return value;
	}

	const nested = record.error;
	const nestedText = text(nested);
	if (nestedText) return nestedText;
	if (nested && typeof nested === 'object') {
		for (const key of ['detail', 'message']) {
			const value = text((nested as Record<string, unknown>)[key]);
			if (value) return value;
		}
	}

	try {
		const serialized = JSON.stringify(error);
		if (serialized && serialized !== '{}') return serialized;
	} catch {
		// Circular provider errors still get the stable user-facing fallback.
	}
	return fallback;
};
