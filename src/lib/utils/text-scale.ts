export const normalizeTextScale = (scale: number = 1): number =>
	scale < 1.125 ? 1 : scale < 1.375 ? 1.25 : 1.5;

export const setTextScale = (scale: number) => {
	if (typeof document === 'undefined') {
		return;
	}

	document.documentElement.style.setProperty('--app-text-scale', `${normalizeTextScale(scale)}`);
};
