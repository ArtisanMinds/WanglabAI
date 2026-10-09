/** Reserve the embedding toolbar's measured footprint in the same-origin frame header. */
export function reserveDshHostControls(frame: HTMLIFrameElement) {
	const controls = frame.closest('#chat-container')?.querySelector<HTMLElement>('.dsh-navbar-actions');
	const property = '--wangh-host-controls-inset';
	const sync = () => {
		const root = frame.contentDocument?.documentElement;
		if (!root) return;
		const seat = frame.getBoundingClientRect();
		const toolbar = controls?.getBoundingClientRect();
		const overlap =
			controls?.closest('.dsh-overlay') &&
			toolbar &&
			toolbar.width > 0 &&
			toolbar.height > 0 &&
			toolbar.bottom > seat.top &&
			toolbar.top < seat.bottom &&
			toolbar.right > seat.left &&
			toolbar.left < seat.right;
		const inset = overlap ? Math.max(0, Math.min(seat.width, seat.right - toolbar.left)) : 0;
		const value = `${inset}px`;
		if (root.style.getPropertyValue(property) !== value) root.style.setProperty(property, value);
	};
	const observer = new ResizeObserver(sync);
	observer.observe(frame);
	if (controls) observer.observe(controls);
	frame.addEventListener('load', sync);
	sync();
	return {
		destroy() {
			observer.disconnect();
			frame.removeEventListener('load', sync);
			frame.contentDocument?.documentElement.style.removeProperty(property);
		}
	};
}
