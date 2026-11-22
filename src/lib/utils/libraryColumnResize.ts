export function resizeLibraryColumn(event: PointerEvent, min: number, max: number,
	change: (width: number) => void, finish: () => void) {
	event.preventDefault();
	event.stopPropagation();
	const start = event.clientX;
	const header = (event.currentTarget as HTMLElement).parentElement;
	const base = header?.getBoundingClientRect().width ?? min;
	const move = (next: PointerEvent) => change(Math.round(Math.min(max, Math.max(min, base + next.clientX - start))));
	const end = () => {
		window.removeEventListener('pointermove', move);
		window.removeEventListener('pointerup', end);
		window.removeEventListener('pointercancel', end);
		finish();
	};
	window.addEventListener('pointermove', move);
	window.addEventListener('pointerup', end);
	window.addEventListener('pointercancel', end);
	return end;
}
