export function libraryTaskError(code: string | null | undefined): string {
	const messages: Record<string, string> = {
		interrupted: 'The task was interrupted. Saved results are available.',
		no_source_blocks: 'Recognize the text in this PDF first',
		select_saved_translations: 'Translate a page before exporting',
		document_revision_changed: 'The document changed. Start the task again.',
		document_parser_changed: 'The document changed. Start the task again.',
		manual_translation_reparse_requires_review: 'Review and preserve your edited translations before refreshing text extraction.',
		research_sources_changed: 'The document changed. Start the task again.',
		no_research_evidence: 'No usable evidence was found. Recognize scanned pages or select other papers.',
		research_citations_invalid: 'The report could not be matched to its sources. Try again.',
		vision_model_required: 'Choose a model that can read images, then try again.',
		text_model_required: 'Choose an available text model, then try again.',
		recognition_incomplete: 'Some pages could not be recognized. Retry them or choose another model.',
		recognition_page_unreadable: 'This page could not be read. Try another model or a clearer PDF.',
		recognition_request_failed: 'The model did not respond. Try again or choose another model.',
		model_request_failed: 'The model did not respond. Try again or choose another model.',
		model_output_truncated: 'The model response was incomplete. Try another model.',
		invalid_translation_table: 'The translated table could not preserve its structure. Try another model.',
		translation_table_changed: 'The translated table could not preserve its structure. Try another model.',
		translation_formula_changed: 'The translation changed a formula. Try another model.',
		invalid_translation: 'The model returned an unusable translation. Try again or choose another model.',
		invalid_model_result: 'The model response could not be read. Try again or choose another model.',
		translation_settings_mismatch: 'Translate a page using the current settings before exporting.'
	};
	return messages[code ?? ''] ?? 'The task could not finish. Saved results are available.';
}
