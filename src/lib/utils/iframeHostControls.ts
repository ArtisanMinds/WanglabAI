import type { Action } from 'svelte/action';

/** Share the embedding toolbar's measured footprint and sidebar colors with its same-origin frame. */
export const reserveDshHostControls: Action<HTMLIFrameElement, string> = (frame) => {
	const controls = frame.closest('#chat-container')?.querySelector<HTMLElement>('.dsh-navbar-actions');
	const property = '--wangh-host-controls-inset';
	const colorProperty = '--wangh-host-sidebar-control-ink';
	const hoverProperty = '--wangh-host-sidebar-control-hover';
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
		if (controls) {
			const style = getComputedStyle(controls);
			for (const [name, color] of [
				[colorProperty, style.color],
				[hoverProperty, style.getPropertyValue('--wangh-sidebar-control-hover').trim()]
			]) {
				if (color) root.style.setProperty(name, color);
				else root.style.removeProperty(name);
			}
		}
	};
	const observer = new ResizeObserver(sync);
	observer.observe(frame);
	if (controls) observer.observe(controls);
	frame.addEventListener('load', sync);
	window.addEventListener('wangh:theme-changed', sync);
	sync();
	return {
		update: sync,
		destroy() {
			observer.disconnect();
			frame.removeEventListener('load', sync);
			window.removeEventListener('wangh:theme-changed', sync);
			frame.contentDocument?.documentElement.style.removeProperty(property);
			frame.contentDocument?.documentElement.style.removeProperty(colorProperty);
			frame.contentDocument?.documentElement.style.removeProperty(hoverProperty);
		}
	};
};
