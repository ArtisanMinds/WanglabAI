export function checkpoint(text: string): string {
  return [
    `## Primary Request and Intent\n- ${text}`,
    '## Key Technical Concepts\n- (none)',
    '## Files and Code\n- (none)',
    '## Errors and Fixes\n- (none)',
    '## Pending Jobs\n- (none)',
    '## Current Work\n- (none)',
    '## Next Step\n- (none)',
    '## Critical Context\n- (none)',
  ].join('\n\n')
}
