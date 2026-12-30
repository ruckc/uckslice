import type { Attachment } from 'svelte/attachments';

/**
 * Attachment (`{@attach fillHeight()}`): on wide screens, stretch a viewer down to the bottom of the window (less `gap` px),
 * never below `min` px. Narrow screens keep the element's own CSS height. Recomputed on resize and when the layout above moves.
 */
export function fillHeight(
	opts: { min?: number; gap?: number; wide?: number } = {}
): Attachment<HTMLElement> {
	const { min = 448, gap = 24, wide = 1000 } = opts;
	return (el) => {
		const apply = () => {
			if (window.innerWidth <= wide) {
				el.style.height = '';
				return;
			}
			const top = el.getBoundingClientRect().top + window.scrollY;
			const h = `${Math.max(min, Math.round(window.innerHeight - top - gap))}px`;
			if (el.style.height !== h) el.style.height = h;
		};
		apply();
		window.addEventListener('resize', apply);
		// things above the viewer (a callout, the job panel) move its top
		const ro = new ResizeObserver(apply);
		ro.observe(document.body);
		return () => {
			window.removeEventListener('resize', apply);
			ro.disconnect();
		};
	};
}
