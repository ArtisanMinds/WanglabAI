/** Keep long embedded transcripts from reflowing on every sidebar pointer move. */
export function freezeDuringSidebarResize(frame: HTMLIFrameElement) {
	const root = frame.ownerDocument.documentElement;
	let previousWidth: string | null = null;
	let markedRoot: HTMLElement | null = null;

	const restore = () => {
		if (previousWidth !== null) frame.style.width = previousWidth;
		previousWidth = null;
		markedRoot?.removeAttribute('data-sidebar-resizing');
		markedRoot = null;
	};
	const sync = () => {
		if (!root.hasAttribute('data-sidebar-resizing')) {
			restore();
			return;
		}
		if (previousWidth === null) {
			previousWidth = frame.style.width;
			frame.style.width = `${frame.getBoundingClientRect().width}px`;
		}
		const nextRoot = frame.contentDocument?.documentElement ?? null;
		if (nextRoot !== markedRoot) markedRoot?.removeAttribute('data-sidebar-resizing');
		markedRoot = nextRoot;
		markedRoot?.setAttribute('data-sidebar-resizing', '');
	};
	const observer = new MutationObserver(sync);
	observer.observe(root, { attributes: true, attributeFilter: ['data-sidebar-resizing'] });
	frame.addEventListener('load', sync);
	sync();
	return {
		destroy() {
			observer.disconnect();
			frame.removeEventListener('load', sync);
			restore();
		}
	};
}
