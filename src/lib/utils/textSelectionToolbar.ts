import { autoUpdate } from '@floating-ui/dom';
import { textSelectionToolbarPosition } from './pdfReader';

type SelectionAnchor = { range: Range | null; viewport: HTMLElement };

export function positionTextSelectionToolbar(node: HTMLElement, anchor: SelectionAnchor) {
	const reference = {
		contextElement: anchor.viewport,
		getBoundingClientRect: () => anchor.viewport.getBoundingClientRect()
	};
	function updatePosition() {
		const { range, viewport } = anchor;
		const bounds = viewport.getBoundingClientRect();
		const visual = window.visualViewport;
		const visualLeft = visual?.offsetLeft ?? 0;
		const visualTop = visual?.offsetTop ?? 0;
		const visible = {
			left: Math.max(bounds.left + viewport.clientLeft, visualLeft),
			top: Math.max(bounds.top + viewport.clientTop, visualTop),
			right: Math.min(bounds.left + viewport.clientLeft + viewport.clientWidth, visualLeft + (visual?.width ?? window.innerWidth)),
			bottom: Math.min(bounds.top + viewport.clientTop + viewport.clientHeight, visualTop + (visual?.height ?? window.innerHeight))
		};
		const maxWidth = `${Math.max(0, visible.right - visible.left - 16)}px`;
		if (node.style.maxWidth !== maxWidth) node.style.maxWidth = maxWidth;
		const position = range && textSelectionToolbarPosition(Array.from(range.getClientRects()), visible, node.getBoundingClientRect());
		if (position) {
			node.style.left = `${position.left}px`;
			node.style.top = `${position.top}px`;
		}
		node.style.visibility = position ? 'visible' : 'hidden';
	}
	const stop = autoUpdate(reference, node, updatePosition);
	const viewport = anchor.viewport;
	viewport.addEventListener('scroll', updatePosition, { passive: true });
	return {
		update(next: SelectionAnchor) { anchor = next; updatePosition(); },
		destroy() {
			viewport.removeEventListener('scroll', updatePosition);
			stop();
		}
	};
}
