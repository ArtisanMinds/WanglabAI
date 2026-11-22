function load() {
	return Promise.all([
		import('katex'),
		import('katex/contrib/mhchem'),
		import('katex/dist/katex.min.css')
	]).then(([katex]) => katex.default);
}

let renderer: ReturnType<typeof load>;
export function loadKatex() {
	return renderer ??= load();
}
