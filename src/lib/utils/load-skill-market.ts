export function loadSkillMarket() {
	return import('$lib/components/skills/SkillMarket.svelte');
}

export function preloadSkillMarket() {
	void loadSkillMarket().catch(() => {});
}
