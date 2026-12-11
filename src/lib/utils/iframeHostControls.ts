import type { Action } from 'svelte/action';

/** Share both embedding toolbar edges and sidebar colors with the same-origin frame. */
export const reserveDshHostControls: Action<HTMLIFrameElement, string> = (frame) => {
	const container = frame.closest('#chat-container');
	const controls = container?.querySelector<HTMLElement>('.dsh-navbar-actions');
	const leading = container?.querySelector<HTMLElement>('.dsh-navbar-leading');
	const property = '--wangh-host-controls-inset';
	const leadingProperty = '--wangh-host-controls-start-inset';
	const colorProperty = '--wangh-host-sidebar-control-ink';
	const hoverProperty = '--wangh-host-sidebar-control-hover';
	const centerProperty = '--wangh-host-controls-center-y';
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
		if (overlap) {
			const center = `${toolbar.top + toolbar.height / 2 - seat.top}px`;
			if (root.style.getPropertyValue(centerProperty) !== center) root.style.setProperty(centerProperty, center);
		} else {
			root.style.removeProperty(centerProperty);
		}
		const inset = overlap ? Math.max(0, Math.min(seat.width, seat.right - toolbar.left)) : 0;
		const value = `${inset}px`;
		if (root.style.getPropertyValue(property) !== value) root.style.setProperty(property, value);
		const start = leading?.getBoundingClientRect();
		const startOverlap =
			leading?.closest('.dsh-overlay') &&
			start &&
			start.width > 0 &&
			start.height > 0 &&
			start.bottom > seat.top &&
			start.top < seat.bottom &&
			start.right > seat.left &&
			start.left < seat.right;
		const startInset = startOverlap
			? Math.max(0, Math.min(seat.width, start.right - seat.left))
			: 0;
		const startValue = `${startInset}px`;
		if (root.style.getPropertyValue(leadingProperty) !== startValue)
			root.style.setProperty(leadingProperty, startValue);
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
	if (leading) observer.observe(leading);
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
			frame.contentDocument?.documentElement.style.removeProperty(leadingProperty);
			frame.contentDocument?.documentElement.style.removeProperty(colorProperty);
			frame.contentDocument?.documentElement.style.removeProperty(hoverProperty);
			frame.contentDocument?.documentElement.style.removeProperty(centerProperty);
		}
	};
};
