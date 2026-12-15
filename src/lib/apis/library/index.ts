import { WEBUI_API_BASE_URL } from '$lib/constants';
import { readChatErrorMessage } from '$lib/utils/chatError';
import type { WorkspaceQuota } from '$lib/apis/projects';
import type { PdfViewState } from '$lib/utils/pdfReader';
import { v4 as uuidv4 } from 'uuid';

export type LibraryPaper = {
	id: string; document_id: string; title: string; filename: string; size: number;
	page_count: number | null; status: string; parse_version: string | null; source_version?: string;
	tags: string[]; favorite: boolean; folder_id?: string | null;
	read_progress: Partial<PdfViewState> & { page?: number; page_count?: number; progress?: number };
	metadata: Record<string, unknown>; created_at: number; updated_at: number;
	translation?: LibraryTranslationProgress | null;
	shared_group_ids?: string[];
	processing?: LibraryProcessing;
	supplement_summary?: LibrarySupplementSummary | null;
};
export type LibraryProcessing = 'done' | 'running' | 'failed' | 'none';
export type LibraryAuthor = {
	id?: string; given?: string; family?: string; name?: string; affiliation?: string[];
	affiliation_ids?: string[]; markers?: string[]; orcid?: string; email?: string; url?: string;
	co_first?: boolean; corresponding?: boolean;
	evidence?: Array<{ page_index?: number; region_id?: string; text: string; role?: string }>;
};
export type LibraryFunding = {
	funder?: string; award_numbers?: string[]; recipient?: string; text?: string;
	evidence?: LibraryAuthor['evidence'];
};
export const libraryArticleTypes = { research: 'Research', review: 'Review', report: 'Report', comment: 'Comment', other: 'Other' } as const;
export type LibraryArticleType = keyof typeof libraryArticleTypes;
export type LibraryBib = {
	article_type?: LibraryArticleType | null;
	item_type?: string; title?: string; title_translation?: string; authors?: LibraryAuthor[];
	venue?: string; venue_short?: string; publisher?: string; issn?: string[]; isbn?: string;
	year?: number | null; month?: number | null; day?: number | null; volume?: string; issue?: string; pages?: string;
	doi?: string; arxiv_id?: string; url?: string; abstract?: string; language?: string;
	keywords?: string[]; keywords_translation?: string[]; keywords_zh?: string[]; keywords_en?: string[]; categories?: string[]; summary?: string;
	affiliations?: Array<{ id?: string; name: string; markers?: string[]; evidence?: LibraryAuthor['evidence'] }>;
	funding?: LibraryFunding[];
	references?: Array<{ doi?: string; title?: string; year?: number }>;
	metrics?: { journal?: string; impact_factor?: number | null; jcr_quartile?: string | null; cas_quartile?: string | null; cas_year?: number | null; year?: number | null } | null;
	source?: string; updated_at?: number;
};
export type LibraryLink = {
	id: string; url: string; kind: 'wechat' | 'web'; title: string; account?: string; author?: string;
	published_at?: number | null; summary?: string; dois?: string[]; doi_match?: boolean | null; added_at: number;
};
export type LibraryReadingStatus = 'to_read' | 'reading' | 'read';
export type LibraryWorkItem = {
	kind: string; status: string; stage?: string | null; completed?: number | null; total?: number | null;
	requested_total?: number; retry_done?: number; reused_pages?: number;
	graph_batches_done?: number; graph_batches_total?: number;
	error?: string | null; failed_pages?: number[]; retry_job?: Pick<LibraryJob, 'id' | 'status' | 'error' | 'result' | 'retry_graph'>;
};
export type LibraryTranslationProgress = {
	completed: number; total: number; target_language: string; active_job: LibraryWorkItem | null;
	not_required?: boolean; source_language?: string | null;
};
export type LibraryWork = Record<string, LibraryWorkItem>;
export const libraryProcessing = (token: string, groupId: string, signal: AbortSignal) =>
	request<{revision:string; items:LibraryWork; active_tasks?: number}>(token, '/processing' + (groupId ? '?' + new URLSearchParams({group_id:groupId}) : ''), {signal});
export type LibraryFolder = {
	id: string; parent_id: string | null; name: string; is_default: boolean;
	workspace_root: string; paper_count: number; direct_paper_count?: number;
};
export type LibraryGuideReasoningOptions = Record<string, { levels: string[]; default: string | null }>;
export type LibrarySettings = {
	translation_model_id: string | null; index_model_id: string | null; conversation_model_id?: string | null;
	default_guide_model_id?: string | null;
	guide_reasoning_effort?: string | null;
	guide_reasoning_options?: LibraryGuideReasoningOptions;
	recognition_model_id?: string | null; auto_recognize?: boolean;
	target_language: string; glossary: Record<string, string>; enabled?: boolean; folder_id?: string | null;
	/** The Library folder among the user's folders; hidden, its files no longer count toward storage. */
	folder_visible?: boolean;
	translation_instructions?: string; default_translation_prompt?: string;
	/** Group term tables in use: `glossary` and `translation_instructions` merge the tables left on. */
	group_translation?: Array<{ group_id: string; name: string; glossary: Record<string, string>; translation_instructions: string;
		tables?: (LibraryGlossaryTable & { enabled: boolean })[] }>;
	/** Group term tables ("group_id:table_id") this user leaves out of translations. */
	glossary_tables_off?: string[];
	/** Whether my own glossary applies to my translations; on unless turned off. */
	personal_glossary?: boolean;
};
export type LibraryJob = {
	id: string; paper_id: string; kind: string; status: string; model_id: string | null;
	result: Record<string, unknown> | null; error: string | null; created_at: number; updated_at?: number;
	retry_graph?: boolean;
	paper_title?: string;
};
export type LibraryGroupRole = 'manager' | 'member';
/** Group papers (本组成果) are the group's own publications on the same timeline as shared papers, never
 * counted as shares. The role follows the member authors: led when one is first, co-first or corresponding. */
export type LibraryGroupCollection = 'shared' | 'output' | 'all';
export type LibraryOutputRole = 'led' | 'participated';
export type LibraryAuthorMark = { index: number; name: string; first: boolean; co_first: boolean; corresponding: boolean; co_first_rank?: number | null; corresponding_count?: number };
/** Group papers only: `member_authors` are author indices; `role` only while the paper has no author list;
 * `published` is `YYYY-MM-DD`, `YYYY-MM`, `YYYY` or null when cleared. */
export type LibraryOutputChanges = { member_authors?: number[]; role?: LibraryOutputRole; published?: string | null };
export type LibraryShareChanges = { tags?: string[]; note?: string; category?: string; created_at?: number; links?: string[]; bib?: LibraryBib };
export type LibraryShareRequestValues = Partial<Record<keyof LibraryShareChanges | keyof LibraryOutputChanges, unknown>>;
export type LibraryShareRequest = {
	id: string; share_id: string; share_title: string; kind: 'metadata' | 'version';
	status: 'pending' | 'approved' | 'rejected' | 'stale'; user_id: string; user_name: string;
	/** Requested values; a group paper's member authors are shown as their names. */
	created_at: number; changes?: LibraryShareRequestValues; before?: LibraryShareRequestValues;
	version_title?: string; version_before?: { title: string; version: number };
	decided_at?: number; decided_by?: string; decided_by_name?: string; reason?: string; replies?: LibraryRequestReply[];
};
/** A manager's reply on a request; `other` answered without deciding. */
export type LibraryRequestReply = { at: number; outcome: 'approved' | 'rejected' | 'stale' | 'other'; text: string; by_name: string };
export type LibraryRequestDecision = 'approve' | 'reject' | 'other';
/** The site administrator applies for a user; managers approve or decline, and the first decision stands. */
export type LibraryJoinRequest = {
	id: string; user_id: string; name: string; email: string; status: 'pending' | 'approved' | 'rejected' | 'joined';
	created_at: number; decided_at: number | null; decided_by_name: string;
};
export type LibraryGroup = {
	id: string; name: string; description: string; role: LibraryGroupRole; member_count: number; share_count: number; can_share?: boolean; unread?: number;
	section?: string; output_count?: number; storage_used?: number; storage_limit?: number; settings?: LibraryGroupSettings;
	/** The designated main manager (PI), who pays for the group's own papers and shared-area conversations. */
	pi_name?: string;
	/** Join requests awaiting this manager's group. */
	pending_joins?: number;
	/** Share requests awaiting this manager's decision. */
	pending_requests?: number;
};
/** A row of the site administrator's research group overview. */
export type ResearchGroupOverviewItem = {
	id: string; name: string; description: string; section: string; main_manager_id: string | null; main_manager_name: string;
	manager_count: number; active: boolean; member_count: number; share_count: number; output_count: number;
	storage_used: number; storage_limit: number; pending_joins: number;
	/** False for a group switched off as a research group; it stays listed so it can be switched back on. */
	enabled: boolean;
};
/** `role` main is the PI: the main manager the site administrator designates, who pays for the group's AI processing. */
export type ResearchGroupRosterMember = {
	user_id: string; name: string; email: string; role: ResearchGroupMembership['role']; identity: string; joined_at: number | null;
};
export type ResearchGroupDetail = ResearchGroupOption & {
	enabled: boolean; main_manager_id: string | null; members: ResearchGroupRosterMember[]; join_requests: LibraryJoinRequest[];
};
export type LibraryTermProposal = {
	id: string; user_id: string; user_name: string; term: string; translation: string; previous: string | null; note: string;
	status: 'pending' | 'approved' | 'rejected'; created_at: number; decided_at?: number; decided_by_name?: string;
	replies?: LibraryRequestReply[];
	/** The term table the suggestion is for; null when the group had no table yet. */
	table_id?: string | null; table_name?: string;
};
export type WeekPeriod = 'last_week' | '1w' | '2w' | '4w' | 'all' | 'custom_weeks';
export type LibraryGroupStatsPeriod = WeekPeriod | '7d' | '14d' | '30d' | 'last_month' | 'custom';
export type LibraryGroupDateRange = { start_date: string; end_date: string; days: number };
export type LibraryGroupKeyword = { name: string; translation: string; count: number };
/** `share` is a fraction of the papers shared in the window. */
export type LibraryGroupRanked = { name: string; short_name?: string; count: number; share: number };
export type LibraryGroupShareType = 'journalArticle' | 'conferencePaper' | 'preprint' | 'other';
export type LibraryGroupTypeSplit = { type: LibraryGroupShareType; count: number; share: number }[];
export type LibraryGroupOutputPositions = { first: number; co_first: number; corresponding: number; other: number };
type LibraryGroupOutputPeriod = {
	total: number; led: number; participated: number; positions: LibraryGroupOutputPositions; unattributed: number;
};
/** All time or one publication year. `by_year` labels are years or 'earlier' (older than ten years);
 * `by_month` has twelve rows when a year is selected. */
export type LibraryGroupOutputStats = {
	page: number; page_size: number;
	year: number | null; years: number[]; configured: boolean; total: number; led: number; participated: number; unattributed: number;
	by_year: ({ label: string } & LibraryGroupOutputPeriod)[];
	by_month: ({ month: number } & LibraryGroupOutputPeriod)[];
	types: LibraryGroupTypeSplit; venues: LibraryGroupRanked[]; institutions: LibraryGroupRanked[];
	keywords: (LibraryGroupRanked & Pick<LibraryGroupKeyword, 'translation'>)[];
	positions: LibraryGroupOutputPositions & { co_author: number };
	coverage: { translated: number; not_required?: number; guided: number; both: number; translated_only: number; guided_only: number; neither: number };
	by_role: Record<LibraryOutputRole, {
		total: number; types: LibraryGroupTypeSplit; positions: LibraryGroupOutputPositions;
		venues: LibraryGroupRanked[]; institutions: LibraryGroupRanked[]; keywords: LibraryGroupRanked[];
	}>;
	/** Member authors: led when first, co-first or corresponding on that paper. */
	authors: { name: string; led: number; participated: number; first: number; co_first: number; corresponding: number }[];
	latest: { share_id: string; title: string; role: LibraryOutputRole | null; published: string | null; venue: string; short_name?: string; member_authors: LibraryAuthorMark[] }[];
};
export type LibraryGroupKeywordPair = { name: string; translation: string; shared: number; ours: number };
/** All-time keywords in shared papers and group publications. */
export type LibraryGroupRelation = {
	overlap: LibraryGroupKeywordPair[]; unread: LibraryGroupKeywordPair[];
};
/** What was shared in one window of Beijing days; members ranked by shares in the window. */
export type LibraryGroupStats = {
	period: LibraryGroupStatsPeriod; range: LibraryGroupDateRange; shares: number; sharers: number;
	daily: { date: string; shares: number }[];
	weekly?: { start: string; end: string; shares: number }[];
	trend?: { granularity: 'day' | 'week' | 'month' | 'year'; items: { start: string; end: string; shares: number }[] };
	types: LibraryGroupTypeSplit;
	journals: LibraryGroupRanked[]; conferences: LibraryGroupRanked[];
	years: { label: string; count: number; share: number }[];
	keywords: LibraryGroupKeyword[]; sharing_members: (LibraryGroupRanked & { rank: number })[];
	keyword_edges?: { source: string; target: string; count: number }[];
};
/** A group term table with its own translation requirements. An empty name is the group's original glossary. */
export type LibraryGlossaryTable = { id: string; name: string; instructions: string; terms: Record<string, string> };
/** `glossary` and `translation_instructions` merge every table; the earlier table wins a shared term. */
export type LibraryGroupSettings = { glossaries: LibraryGlossaryTable[]; glossary: Record<string, string>; translation_instructions: string;
	categories: string[]; affiliation_keywords?: string[]; guide_vocabulary?: string[] };
export type LibraryMemberProfile = { identity?: string; cohort?: string; topic?: string; status?: string; note?: string };
export type LibraryGroupMember = {
	user_id: string; name: string; email: string; role: LibraryGroupRole; profile: LibraryMemberProfile; joined_at: number | null;
	/** The main manager, changed or removed only by the site administrator. */
	main?: boolean;
	/** Over the requested period: shares, the latest share time and the top three themes. */
	contributions: { shares: number; last_shared_at: number | null; topics: { name: string; count: number }[] };
};
export type LibraryGroupShare = {
	id: string; group_id: string; user_id: string | null; sharer_name: string; title: string; note: string; tags: string[];
	bib?: LibraryBib;
	/** Links shown with the paper, such as the group's WeChat article ('wechat'). */
	links?: { url: string; kind: 'wechat' | 'web' }[];
	include_translations: boolean; page_count: number | null; filename: string; comment_count: number;
	library_paper_id: string | null; translation: LibraryTranslationProgress | null; created_at: number; updated_at: number;
	shared_day: string; in_library?: boolean; is_new?: boolean; processing?: LibraryProcessing; processing_job?: LibraryWorkItem | null;
	category: string; version: number;
	collection?: 'shared' | 'output'; role?: LibraryOutputRole | null; published?: string | null; publication_date?: string | null; member_authors?: LibraryAuthorMark[];
	annotations: Array<{ page_index: number; quote: string; color: string; content: string }>;
	supplement_count?: number; supplement_kinds?: LibrarySupplementKind[];
	supplement_summary?: LibrarySupplementSummary | null;
	/** With a search: the supplementary material that matched, by name or by its processed text. */
	supplement_hit?: { supplement_id: string; name: string; page?: number; text?: string };
};
export const memberIdentities = ['PI', 'Faculty', 'Postdoc', 'PhD', 'Master', 'Undergrad', 'RA', 'Visiting', 'Unassigned'] as const;
export type ResearchGroupDetails = { name: string; description: string; section: string };
export type ResearchGroupOption = ResearchGroupDetails & { id: string };
/** `main` is the main manager: the only manager the site administrator appoints. */
export type ResearchGroupMembership = { group_id: string; role: LibraryGroupRole | 'main'; identity: string };
/** Research groups named in a user's 分组 (user tags), split as the admin billing pages split them. */
export const userTagGroups = <T extends { name: string }>(userTags: string, groups: T[]) => {
	const tags = new Set(userTags.split(/[\n,，;；/|]+/).map((tag) => tag.trim()).filter(Boolean));
	if (userTags.trim()) tags.add(userTags.trim());
	return groups.filter((group) => tags.has(group.name));
};
export type LibraryGroupLogAction = 'shared' | 'edited' | 'version' | 'removed' | 'requested' | 'approved' | 'rejected' | 'stale'
	| 'supplement_added' | 'supplement_removed' | 'translation_edited'
	| 'joined' | 'member_added' | 'join_requested' | 'join_approved' | 'join_rejected' | 'member_removed'
	| 'manager_appointed' | 'manager_removed' | 'main_manager_set';
export type LibraryGroupLogEntry = {
	id: string; share_id: string; share_title: string; share_active: boolean; action: LibraryGroupLogAction; at: number;
	user_id: string | null; user_name: string;
	changes?: Partial<Record<keyof LibraryShareChanges | keyof LibraryOutputChanges, [unknown, unknown]>>;
	/** Present on events of group papers. */
	collection?: 'output';
	/** A share submitted for another member names them; a translation correction gives its page. */
	on_behalf_of_name?: string; page?: number;
	version?: { from: { version: number; title: string }; to: { version: number; title: string } };
	request_id?: string; request_kind?: 'metadata' | 'version'; requester_name?: string; reason?: string;
	supplement?: { name: string; size: number; kind: LibrarySupplementKind };
	/** Membership events (managers only); an administrator acting for someone is named separately. */
	member_id?: string; member_name?: string; by_admin_name?: string;
};
export type LibraryGroupComment = {
	id: string; share_id: string; user_id: string; user_name: string; parent_id: string | null;
	page_index: number | null; anchor: { quote?: string } | null; content: string; deleted: boolean; created_at: number;
};
export type LibraryNote = {
	id: string; paper_id: string; title: string; content: string; revision: number;
};
export type LibraryAnnotation = {
	id: string; page_index: number; content: string; color: string; revision: number; kind?: 'highlight' | 'note';
	/** The PDF it was made on; another than the paper's current one means a previous version. */
	document_id?: string;
	anchor: { quote: string; rects?: Array<{ page: number; x: number; y: number; width: number; height: number }> };
};
export type LibraryBlock = {
	id: string; paper_id: string; source_id: string; page_index: number; page: number; text: string;
	bbox?: [number, number, number, number];
	kind?: string;
	meta?: { language?: string; region_id?: string; page_id?: string; label?: string; heading_id?: string; material_region_id?: string; paragraph_start?: boolean; [key: string]: unknown };
};
export type LibraryPageNote = {
	id: string; page_index: number; kind: 'footnote' | 'metadata'; text: string; language?: string;
	bbox?: LibraryBlock['bbox'] | null; marker?: string; metadata_type?: string;
};
export type LibraryArtifact = {
	id: string; kind: string; model_id: string | null; created_at: number;
	data: { block_id?: string; page_index?: number; source?: string; translation?: string; target_language?: string; revision?: number; manually_edited?: boolean; updated_at?: number; [key: string]: unknown };
};
export type LibrarySearchHit = {
	paper_id: string; title: string; source_id: string; page: number; text: string; score?: number;
};
type Items<T> = { items: T[]; total?: number; offset?: number; limit?: number };

const endpoint = `${WEBUI_API_BASE_URL}/library`;
const id = encodeURIComponent;
export async function libraryResponse(token: string, path: string, init: RequestInit = {}): Promise<Response> {
	const response = await fetch(`${endpoint}${path}`, {
		...init,
		headers: {
			Accept: 'application/json', Authorization: `Bearer ${token}`,
			...(init.body && !(init.body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
			...init.headers
		}
	});
	if (!response.ok) {
		const body = await response.json().catch(() => ({}));
		throw Object.assign(new Error(readChatErrorMessage(body, `Request failed (${response.status})`)),
			{ status: response.status, code: body.detail?.code, detail: typeof body.detail === 'object' ? body.detail : undefined });
	}
	return response;
}
export async function request<T>(token: string, path: string, init: RequestInit = {}): Promise<T> {
	const response = await libraryResponse(token, path, init);
	return response.status === 204 ? undefined as T : response.json();
}
export type LibraryFilters = { article_type?: string; folder_id?: string | null; tag?: string | null; tags?: string[]; favorite?: boolean; sort?: string; timeline?: boolean };
export function listPapers(token: string, query = '', page = 1, signal?: AbortSignal, folderId?: string | null, filters: LibraryFilters = {}) {
	const params = new URLSearchParams({ query, page: String(page), page_size: '30', ...((folderId ?? filters.folder_id) ? { folder_id: (folderId ?? filters.folder_id)! } : {}), ...(filters.tag ? { tag: filters.tag } : {}), ...(filters.favorite !== undefined ? { favorite: String(filters.favorite) } : {}), ...(filters.sort ? { sort: filters.sort } : {}) });
	for (const tag of filters.tags ?? []) params.append('tags', tag);
	if (filters.timeline) params.set('timeline', 'true');
	if (filters.article_type) params.set('article_type', filters.article_type);
	if (params.toString().length > 4096) {
		return request<Items<LibraryPaper> & { total: number; page: number; page_size: number; article_types?: LibraryArticleType[]; days?: Array<{day:string;count:number}> }>(token,
			'/papers/search', { signal, method: 'POST', body: JSON.stringify({ query, page, page_size: 30,
				...((folderId ?? filters.folder_id) ? { folder_id: folderId ?? filters.folder_id } : {}),
				...(filters.tag ? { tag: filters.tag } : {}), ...(filters.tags ? { tags: filters.tags } : {}),
				...(filters.favorite !== undefined ? { favorite: filters.favorite } : {}), ...(filters.sort ? { sort: filters.sort } : {}),
				...(filters.timeline ? { timeline: true } : {}), ...(filters.article_type ? { article_type: filters.article_type } : {}) }) });
	}
	return request<Items<LibraryPaper> & { total: number; page: number; page_size: number; article_types?: LibraryArticleType[]; days?: Array<{day:string;count:number}> }>(token,
		`/papers?${params}`, { signal });
}
export const listLibraryTags = (token: string, folderId?: string | null, signal?: AbortSignal) =>
	request<Items<{ name: string; count: number }>>(token, `/tags${folderId ? `?folder_id=${id(folderId)}` : ''}`, { signal });
export type LibraryDuplicatePolicy = 'reuse' | 'confirm' | 'add';
export type LibraryGroupCopy = { group_id: string; group_name: string; share_id: string; title: string; sharer_name: string | null; collection: 'shared' | 'output' };
export const libraryDuplicate = (error: unknown): { own: boolean; groups: LibraryGroupCopy[] } => {
	const detail = (error as { detail?: { own?: boolean; groups?: LibraryGroupCopy[] } } | null)?.detail;
	return { own: detail?.own ?? true, groups: detail?.groups ?? [] };
};
export const isLibraryDuplicate = (error: unknown, group = false) =>
	typeof error === 'object' && error !== null && 'code' in error && error.code === (group ? 'library_group_duplicate' : 'library_duplicate');

export function uploadPaper(token: string, file: File, folderId?: string | null, duplicatePolicy?: LibraryDuplicatePolicy, onProgress?: (fraction: number) => void, autoGuide = false, repairQuote?: LibraryUploadCitationRepair, articleType?: string) {
	const body = new FormData(); body.append('file', file);
	const query = new URLSearchParams({ ...(articleType ? { article_type: articleType } : {}), ...(folderId ? { folder_id: folderId } : {}), ...(duplicatePolicy ? { duplicate_policy: duplicatePolicy } : {}), ...(autoGuide ? { auto_guide: 'true' } : {}) });
	if (autoGuide && repairQuote) {
		query.set('citation_repair_model_id', repairQuote.citation_repair_model_id);
		query.set('citation_repair_budget', String(repairQuote.citation_repair_budget));
	}
	return uploadBody<LibraryPaper & LibraryGuideStart>(token, `/papers${query.size ? `?${query}` : ''}`, body, onProgress);
}
/** An earlier PDF of a paper, newest last; `metadata.versions` on the paper. */
export type LibraryPaperVersion = { document_id: string; sha256: string; filename: string; size: number; page_count: number | null; replaced_at: number };
/** A hand-edited translation whose paragraph changed when the text was extracted again; `metadata.orphaned_corrections`. */
export type LibraryOrphanedCorrection = { page_index: number | null; source: string; translation: string; edited_at: number };
export function replacePaperPdf(token: string, paperId: string, file: File, duplicatePolicy?: 'confirm' | 'add') {
	const body = new FormData(); body.append('file', file);
	return request<LibraryPaper & { job: LibraryJob | null; shared_previous_version: boolean }>(token,
		`/papers/${id(paperId)}/replace${duplicatePolicy ? `?duplicate_policy=${duplicatePolicy}` : ''}`, { method: 'POST', body });
}
export const paperVersionUrl = (paperId: string, documentId: string) => `${endpoint}/papers/${id(paperId)}/versions/${id(documentId)}/content`;
export const clearOrphanedCorrections = (token: string, paperId: string) =>
	request<void>(token, `/papers/${id(paperId)}/orphaned-corrections`, { method: 'DELETE' });
export const listLibraryFolders = (token: string, signal?: AbortSignal) =>
	request<{ root_id: string; items: LibraryFolder[] }>(token, '/folders', { signal });
/** `library_counted` is false while the Library folder is hidden: its files stay but leave the quota. */
export type LibraryStorage = WorkspaceQuota & {
	library_bytes: number; library_counted: boolean; other_bytes: number | null; writing_bytes: number;
};
export const getLibraryStorage = (token: string, group: string, signal?: AbortSignal) =>
	request<LibraryStorage>(token, '/storage' + (group ? '?' + new URLSearchParams({ group_id: group }) : ''), { signal });
export const createLibraryFolder = (token: string, name: string, parentId: string) =>
	request<LibraryFolder>(token, '/folders', { method: 'POST', body: JSON.stringify({ name, parent_id: parentId }) });
export const updateLibraryFolder = (token: string, folderId: string, patch: { name?: string; parent_id?: string | null }) =>
	request<LibraryFolder>(token, `/folders/${id(folderId)}`, { method: 'PATCH', body: JSON.stringify(patch) });
export const deleteLibraryFolder = (token: string, folderId: string) =>
	request<void>(token, `/folders/${id(folderId)}`, { method: 'DELETE' });
export const getPaper = (token: string, paperId: string, signal?: AbortSignal, reader = false) =>
	request<LibraryPaper>(token, `/papers/${id(paperId)}${reader ? '?reader=true' : ''}`, { signal });
export const saveReadingProgress = (token: string, paperId: string, progress: LibraryPaper['read_progress']) =>
	request<void>(token, `/papers/${id(paperId)}`, { method: 'PATCH', keepalive: true,
		headers: { Prefer: 'return=minimal' }, body: JSON.stringify({ read_progress: progress }) });
export const updatePaper = (token: string, paperId: string, patch: Partial<LibraryPaper>, options: Pick<RequestInit, 'keepalive'> = {}) =>
	request<LibraryPaper>(token, `/papers/${id(paperId)}`, { ...options, method: 'PATCH', body: JSON.stringify(patch) });
export const paperContentUrl = (paperId: string) => `${endpoint}/papers/${id(paperId)}/content`;
export const shareContentUrl = (shareId: string) => `${endpoint}/groups/shares/${id(shareId)}/content`;
export const listBlocks = (token: string, paperId: string, pageIndex: number, signal?: AbortSignal) =>
	request<Items<LibraryBlock> & { page_notes?: LibraryPageNote[] }>(token, `/papers/${id(paperId)}/blocks?page_index=${pageIndex}&limit=500`, { signal });
export const getLibrarySettings = (token: string, paperId?: string) => request<LibrarySettings>(token, `/settings${paperId ? `?paper_id=${id(paperId)}` : ''}`);
export const saveLibrarySettings = (token: string, settings: Partial<LibrarySettings>, paperId?: string) =>
	request<LibrarySettings>(token, `/settings${paperId ? `?paper_id=${id(paperId)}` : ''}`, { method: 'PUT', body: JSON.stringify(settings) });
export const listNotes = (token: string, paperId: string) => request<Items<LibraryNote>>(token, `/papers/${id(paperId)}/notes`);
export type PersonalNoteRow = { id: string; paper_id: string; paper_title: string; kind: 'note' | 'annotation'; page: number | null; title: string; excerpt: string; revision: number; updated_at: number };
export type GroupNotesRow = { id: string; paper_title: string; notes: number; annotations: number; updated_at: number };
export type SharedNoteRow = { id: string; title: string; updated_at: number; author: string; older_version: boolean; can_withdraw: boolean };
type SharedNotes = { notes: SharedNoteRow[]; annotations: { page: number; quote: string; content: string }[] };
export const libraryNoteOverview = (token: string, group: string, query: string, offset: number, signal: AbortSignal) =>
	request<{ items: (PersonalNoteRow | GroupNotesRow)[]; has_more: boolean }>(token,
		`/notes?${new URLSearchParams({ ...(group ? { group_id: group } : {}), query, offset: String(offset) })}`, { signal });
export const noteShareTargets = (token: string, noteId: string) =>
	request<Items<{ id: string; group_name: string; title: string; created_at: number }>>(token, `/notes/${id(noteId)}/targets`);
export const publishReadingNote = (token: string, shareId: string, note: { id: string; revision: number }) =>
	request<{ id: string }>(token, `/groups/shares/${id(shareId)}/notes`, { method: 'POST', body: JSON.stringify({ note_id: note.id, revision: note.revision }) });
export const sharedReadingNotes = (token: string, shareId: string) =>
	request<SharedNotes>(token, `/groups/shares/${id(shareId)}/notes`);
export const sharedNoteContent = (token: string, shareId: string, noteId: string) =>
	request<{ content: string }>(token, `/groups/shares/${id(shareId)}/notes/${id(noteId)}`);
export const withdrawReadingNote = (token: string, shareId: string, noteId: string) =>
	request<SharedNotes & { deleted: boolean; updated_at: number }>(token, `/groups/shares/${id(shareId)}/notes/${id(noteId)}`, { method: 'DELETE' });
export const saveNote = (token: string, paperId: string, note: Partial<LibraryNote>) => note.id
	? request<LibraryNote>(token, `/notes/${id(note.id)}`, { method: 'PATCH', body: JSON.stringify({ title: note.title, content: note.content, revision: note.revision }) })
	: request<LibraryNote>(token, `/papers/${id(paperId)}/notes`, { method: 'POST', body: JSON.stringify({ title: note.title, content: note.content }) });
export const listAnnotations = (token: string, paperId: string) => request<Items<LibraryAnnotation>>(token, `/papers/${id(paperId)}/annotations`);
export const addAnnotation = (token: string, paperId: string, annotation: Partial<LibraryAnnotation>) =>
	request<LibraryAnnotation>(token, `/papers/${id(paperId)}/annotations`, { method: 'POST', body: JSON.stringify(annotation) });
export const listArtifacts = (token: string, paperId: string, kind = 'translation', pageIndex?: number, signal?: AbortSignal, offset = 0, reading = false) =>
		request<Items<LibraryArtifact>>(token, `/papers/${id(paperId)}/artifacts?${new URLSearchParams({ kind, limit: '500', offset: String(offset), ...(reading ? { reading: 'true' } : ['translation', 'pdf_export'].includes(kind) ? { current_translation: 'true' } : {}), ...(pageIndex !== undefined ? { page_index: String(pageIndex) } : {}) })}`, { signal });
export async function listSavedTranslations(token: string, paperId: string, signal?: AbortSignal) {
	const items: LibraryArtifact[] = [];
	for (let offset = 0; ; offset += 500) {
		const page = await listArtifacts(token, paperId, 'translation', undefined, signal, offset, true);
		items.push(...page.items);
		if (page.items.length < 500 || items.length >= (page.total ?? Infinity)) return items;
	}
}
export const artifactPdfUrl = (paperId: string, artifactId: string, mode: 'mono' | 'dual') =>
	`${endpoint}/papers/${id(paperId)}/artifacts/${id(artifactId)}/pdf?mode=${mode}`;
export const updateTranslationArtifact = (token: string, paperId: string, artifact: LibraryArtifact, translation: string) =>
	request<LibraryArtifact>(token, `/papers/${id(paperId)}/artifacts/${id(artifact.id)}`, {
		method: 'PATCH', body: JSON.stringify({ translation, revision: artifact.data.revision ?? 1 })
	});
/** One saved conversation about a paper or writing project. */
export type LibraryConversationItem = { id: string; title: string; updated_at: number; model_id: string | null };
/** `paid_by_name`: the PI paying for a conversation about a group's paper or writing project. */
export type LibraryConversationTarget = { chat_id: string; model_id: string; folder_id?: string | null; paid_by_name?: string };
export const openPaperConversation = (token: string, paperId: string, modelId?: string, fresh = false) =>
	request<LibraryConversationTarget>(token, `/papers/${id(paperId)}/conversation`,
		{ method: 'POST', body: JSON.stringify({ ...(modelId ? { model_id: modelId } : {}), new: fresh }) });
export const paperConversations = (token: string, paperId: string) =>
	request<{ items: LibraryConversationItem[] }>(token, `/papers/${id(paperId)}/conversations`);
export const deletePaper = (token: string, paperId: string) =>
	request<void>(token, `/papers/${id(paperId)}`, { method: 'DELETE' });
export const deleteAnnotation = (token: string, annotationId: string) =>
	request<void>(token, `/annotations/${id(annotationId)}`, { method: 'DELETE' });
export const updateAnnotation = (token: string, annotation: LibraryAnnotation, patch: { content?: string; color?: string }) =>
	request<LibraryAnnotation>(token, `/annotations/${id(annotation.id)}`, { method: 'PATCH', body: JSON.stringify({ ...patch, revision: annotation.revision }) });
export const deleteNote = (token: string, noteId: string) =>
	request<void>(token, `/notes/${id(noteId)}`, { method: 'DELETE' });
export const importLibraryFile = (token: string, fileId: string, duplicatePolicy?: LibraryDuplicatePolicy) =>
	request<LibraryPaper>(token, '/papers/import-file', { method: 'POST', body: JSON.stringify({ file_id: fileId, duplicate_policy: duplicatePolicy }) });
export const importLibraryWorkspaceFile = (token: string, chatId: string, path: string, duplicatePolicy?: LibraryDuplicatePolicy) =>
	request<LibraryPaper>(token, '/papers/import-workspace', { method: 'POST', body: JSON.stringify({ chat_id: chatId, path, duplicate_policy: duplicatePolicy }) });
export const listJobs = (token: string, paperId: string) => request<Items<LibraryJob>>(token, `/papers/${id(paperId)}/jobs`);
export const createLibraryJob = (token: string, paperId: string, kind: string, modelId: string | null, options = {}) =>
	request<LibraryJob>(token, `/papers/${id(paperId)}/jobs`, {
		method: 'POST', body: JSON.stringify({ kind, model_id: modelId, options, idempotency_key: uuidv4() })
	});
export const cancelLibraryJob = (token: string, jobId: string) =>
	request<LibraryJob>(token, `/jobs/${id(jobId)}/cancel`, { method: 'POST' });
export const retryLibraryGuideJob = (token: string, jobId: string) =>
	request<LibraryJob>(token, `/jobs/${id(jobId)}/retry`, { method: 'POST' });
export const retryGroupShareGuide = (token: string, shareId: string, jobId: string) =>
	request<Pick<LibraryJob, 'id' | 'status'>>(token, `/groups/shares/${id(shareId)}/jobs/${id(jobId)}/retry`, { method: 'POST' });
export const searchLibrary = (token: string, query: string, paperIds: string[] = [], signal?: AbortSignal, filters: LibraryFilters = {}) =>
	request<{ items: LibrarySearchHit[]; status?: string }>(token, '/search', {
		method: 'POST', body: JSON.stringify({ query, paper_ids: paperIds, limit: 12, folder_id: filters.folder_id, tags: filters.tags, tag: filters.tag, favorite: filters.favorite, article_type: filters.article_type }), signal
	});

export const listLibraryJobs = (token: string, active = false, signal?: AbortSignal) =>
	request<Items<LibraryJob>>(token, `/jobs?active=${active}&limit=100`, { signal });
export const listResearchGroups = (token: string) => request<Items<LibraryGroup>>(token, '/groups');
export const getResearchGroup = (token: string, groupId: string) => request<LibraryGroup>(token, `/groups/${id(groupId)}`);
const statsPeriodQuery = (period: LibraryGroupStatsPeriod, range?: {start: string; end: string}) =>
	new URLSearchParams({ period, ...(period === 'custom_weeks' && range ? { start_week: range.start, end_week: range.end } : period === 'custom' ? range : {}) });
export const listGroupMembers = (token: string, groupId: string, period?: WeekPeriod, range?: {start: string; end: string}) =>
	request<Items<LibraryGroupMember>>(token, `/groups/${id(groupId)}/members${period ? '?' + statsPeriodQuery(period, range) : ''}`);
export const searchGroupCandidates = (token: string, groupId: string, query: string, signal?: AbortSignal) =>
	request<Items<{ user_id: string; name: string; email: string }>>(token, `/groups/${id(groupId)}/candidates?query=${id(query)}`, { signal });
export const addGroupMembers = (token: string, groupId: string, userIds: string[]) =>
	request<Items<LibraryGroupMember>>(token, `/groups/${id(groupId)}/members`, { method: 'POST', body: JSON.stringify({ user_ids: userIds }) });
export const removeGroupMember = (token: string, groupId: string, userId: string) =>
	request<void>(token, `/groups/${id(groupId)}/members/${id(userId)}`, { method: 'DELETE' });
export const updateGroupMember = (token: string, groupId: string, userId: string, profile: LibraryMemberProfile) =>
	request<LibraryGroupMember>(token, `/groups/${id(groupId)}/members/${id(userId)}`, { method: 'PATCH', body: JSON.stringify({ profile }) });
export const updateGroupMemberRole = (token: string, groupId: string, userId: string, role: LibraryGroupRole) =>
	request<LibraryGroupMember>(token, `/groups/${id(groupId)}/members/${id(userId)}/role`, { method: 'PUT', body: JSON.stringify({ role }) });
export type LibraryGroupLogFilters = { share_id?: string; member?: string; action?: string; since?: number; until?: number; offset?: number; limit?: number };
export const listGroupLog = (token: string, groupId: string, filters: LibraryGroupLogFilters = {}) =>
	request<{ items: LibraryGroupLogEntry[]; total: number }>(token, `/groups/${id(groupId)}/log?${new URLSearchParams(Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== undefined && value !== '').map(([key, value]) => [key, String(value)])))}`);
export const updateShareVersion = (token: string, shareId: string, paperId: string) =>
	request<LibraryGroupShare>(token, `/groups/shares/${id(shareId)}/version`, { method: 'PUT', body: JSON.stringify({ paper_id: paperId }) });
export const listShareRequests = (token: string, groupId: string) =>
	request<Items<LibraryShareRequest>>(token, `/groups/${id(groupId)}/share-requests`);
export const submitShareRequest = (token: string, shareId: string, proposal:
	{ kind: 'metadata'; changes: LibraryShareChanges & LibraryOutputChanges } | { kind: 'version'; paper_id: string }) =>
	request<LibraryShareRequest>(token, `/groups/shares/${id(shareId)}/requests`, {
		method: 'POST', body: JSON.stringify(proposal)
	});
export const decideShareRequest = (token: string, groupId: string, requestId: string, decision: LibraryRequestDecision, reply = '') =>
	request<LibraryShareRequest>(token, `/groups/${id(groupId)}/share-requests/${id(requestId)}`, {
		method: 'POST', body: JSON.stringify({ decision, reply })
	});
export const listJoinRequests = (token: string, groupId: string) =>
	request<Items<LibraryJoinRequest>>(token, `/groups/${id(groupId)}/join-requests`);
export const decideJoinRequest = (token: string, groupId: string, requestId: string, approve: boolean) =>
	request<LibraryJoinRequest>(token, `/groups/${id(groupId)}/join-requests/${id(requestId)}`, { method: 'POST', body: JSON.stringify({ approve }) });
export const saveGroupSettings = (token: string, groupId: string,
	settings: Partial<Omit<LibraryGroupSettings, 'glossaries'>> & { guide_vocabulary_base?: string[]; glossaries?: (Omit<LibraryGlossaryTable, 'id'> & { id?: string })[] }) =>
	request<LibraryGroupSettings>(token, `/groups/${id(groupId)}/settings`, { method: 'PUT', body: JSON.stringify(settings) });
export type LibraryGroupShareFilters = { article_type?: string; tags?: string[]; days?: number | null; author?: string; sharer?: string[]; collection?: LibraryGroupCollection; role?: LibraryOutputRole; sort?: 'newest' | 'oldest'; offset?: number };
export const listGroupShares = (token: string, groupId: string, query = '', signal?: AbortSignal, filters: LibraryGroupShareFilters = {}) => {
	const params = new URLSearchParams({ ...(query ? { query } : {}), ...(filters.days ? { days: String(filters.days) } : {}), ...(filters.author ? { author: filters.author } : {}), ...(filters.collection ? { collection: filters.collection } : {}), ...(filters.role ? { role: filters.role } : {}), ...(filters.sort ? { sort: filters.sort } : {}), ...(filters.offset ? { offset: String(filters.offset) } : {}), limit: '30' });
	for (const tag of filters.tags ?? []) params.append('tags', tag);
	for (const person of filters.sharer ?? []) params.append('sharer', person);
	if (filters.article_type) params.set('article_type', filters.article_type);
	const longQuery = params.toString().length > 4096;
	return request<Items<LibraryGroupShare> & { tags: { name: string; count: number }[]; authors?: { name: string; count: number }[];
		sharers?: { user_id: string; name: string; count: number }[]; article_types?: LibraryArticleType[]; day_counts: Record<string, number>;
		total: number }>(token,
		`/groups/${id(groupId)}/shares${longQuery ? '/search' : `?${params}`}`,
		longQuery ? { signal, method: 'POST', body: JSON.stringify({ query, ...filters, limit: 30 }) } : { signal });
};
export const listTermProposals = (token: string, groupId: string) =>
	request<Items<LibraryTermProposal>>(token, `/groups/${id(groupId)}/proposals`);
export const proposeTerm = (token: string, groupId: string, input: { table_id?: string | null; term: string; translation: string; note?: string }) =>
	request<LibraryTermProposal>(token, `/groups/${id(groupId)}/proposals`, { method: 'POST', body: JSON.stringify(input) });
export const decideTermProposal = (token: string, groupId: string, proposalId: string, decision: LibraryRequestDecision, reply = '') =>
	request<LibraryTermProposal & { settings: LibraryGroupSettings }>(token, `/groups/${id(groupId)}/proposals/${id(proposalId)}`, { method: 'POST', body: JSON.stringify({ decision, reply }) });
export const getOutputSuggestion = (token: string, groupId: string, paperId: string, signal?: AbortSignal) =>
	request<{ authors: (LibraryAuthorMark & { suggested: boolean })[]; role: LibraryOutputRole | null; publication_date: string | null; configured: boolean }>(token, `/groups/${id(groupId)}/outputs/suggestion?${new URLSearchParams({ paper_id: paperId })}`, { signal });
export const getOutputStats = (token: string, groupId: string, year: number | null = null,
	filters: { role?: LibraryOutputRole | ''; position?: keyof LibraryGroupOutputPositions | 'unattributed' | '' | (keyof LibraryGroupOutputPositions | 'unattributed')[]; page?: number; article_type?: LibraryArticleType | '' } = {}) => {
	const query = new URLSearchParams();
	if (year) query.set('year', String(year));
	if (filters.role) query.set('role', filters.role);
	if (filters.article_type) query.set('article_type', filters.article_type);
	for (const position of Array.isArray(filters.position) ? filters.position : filters.position ? [filters.position] : []) query.append('position', position);
	if (filters.page) query.set('page', String(filters.page));
	return request<LibraryGroupOutputStats>(token, `/groups/${id(groupId)}/outputs/stats?${query}`);
};
export const getGroupRelation = (token: string, groupId: string) =>
	request<LibraryGroupRelation>(token, `/groups/${id(groupId)}/outputs/relation`);
/** `range` (Beijing dates, inclusive) is required for the custom period. */
export const getGroupStats = (token: string, groupId: string, period: LibraryGroupStatsPeriod = '1w', range?: { start: string; end: string }, articleType?: LibraryArticleType | '') => {
	const query = statsPeriodQuery(period, range);
	if (articleType) query.set('article_type', articleType);
	return request<LibraryGroupStats>(token, `/groups/${id(groupId)}/stats?${query}`);
};
export const listGroupTags = (token: string, groupId: string, signal?: AbortSignal) =>
	request<Items<{ name: string; count: number }>>(token, `/groups/${id(groupId)}/tags`, { signal });
/** Labels the group's papers carry that its reading guide vocabulary lacks; managers only. */
export const getVocabularySuggestions = (token: string, groupId: string) =>
	request<Items<{ name: string; count: number }>>(token, `/groups/${id(groupId)}/vocabulary/suggestions`);
export const getSuggestedGroupTags = (token: string, groupId: string, paperId: string, signal?: AbortSignal) =>
	request<Items<string>>(token, `/groups/${id(groupId)}/papers/${id(paperId)}/suggested-tags`, { signal });

/** 课题组分析: the Papers filters plus graph entities; `start`/`end` are inclusive Beijing dates. */
export type LibraryAnalysisRangeKind = 'all' | '3m' | '6m' | '12m' | 'year' | 'custom';
export type LibraryAnalysisConditions = {
	range: { kind: LibraryAnalysisRangeKind; year?: number | null; start?: string | null; end?: string | null };
	collection?: LibraryGroupCollection; role?: LibraryOutputRole | null;
	members?: string[]; tags?: string[]; authors?: string[]; types?: LibraryGroupShareType[]; entities?: string[];
	/** Labels the entities chosen from a graph community. */
	community?: { id?: number | string | null; label: string } | null;
};
export type LibraryAnalysisSectionKey = 'trajectory' | 'progress' | 'citations' | 'led_vs_participated' | 'collaboration' | 'reading_vs_publishing' | 'member_topics' | 'changes';
export type LibraryAnalysisEvidence = { type: 'share' | 'entity' | 'community' | 'institution' | 'member' | 'work'; id: string; label: string };
export type LibraryAnalysisFinding = { text: string; evidence: LibraryAnalysisEvidence[]; period?: string; member?: string; horizon?: 'near' | 'mid' };
export type LibraryAnalysisSection = {
	key: LibraryAnalysisSectionKey; findings: LibraryAnalysisFinding[]; periods?: LibraryAnalysisFinding[]; members?: LibraryAnalysisFinding[];
	insufficient_data?: boolean; skipped?: boolean; error?: string;
};
export type LibraryAnalysisThemeStatus = 'emerging' | 'continuing' | 'split' | 'merged';
export type LibraryAnalysisTheme = {
	community: string; label: string; entities: string[]; paper_ids: string[]; led: number; participated: number; shared: number;
	status?: LibraryAnalysisThemeStatus;
};
export type LibraryAnalysisTransition = {
	from_period: string; to_period: string; kind: LibraryAnalysisThemeStatus | 'fading'; from: string[]; to: string[]; jaccard: number[];
};
export type LibraryAnalysisPaperRef = { share_id: string; when: string; role?: LibraryOutputRole };
/** Entities first seen in `from` that appear in `to` a later month. */
export type LibraryAnalysisCarried = { from: LibraryAnalysisPaperRef; to: LibraryAnalysisPaperRef; lag_months: number; entities: string[] };
export type LibraryAnalysisProgressYear = {
	year: string; papers: number; led: number; participated: number; with_metrics: number; jcr_q1: number; cas_1: number;
	median_impact_factor: number | null; institutions: number; new_institutions: number; share_ids: string[];
};
export type LibraryAnalysisProgress = {
	metrics_edition?: { impact_factor: number; cas: number }; years: LibraryAnalysisProgressYear[];
};
/** A cited work: `doi:…` or `title:…`; `group_paper` and `shared_copy` are share ids. */
export type LibraryAnalysisWork = {
	work: string; title: string; year?: number; papers?: number; share_ids?: string[]; first_cited?: string; last_cited?: string;
	group_paper?: string; shared_copy?: string;
};
export type LibraryAnalysisCitationPeriod = {
	period: string; papers: number; with_references: number; references: number; median_references: number | null;
	median_age: number | null; recent_share: number | null; own_citations: number; new_works: LibraryAnalysisWork[];
};
export type LibraryAnalysisCitations = {
	coverage?: { papers: number; with_references: number; distinct_works: number };
	periods?: LibraryAnalysisCitationPeriod[]; foundations?: LibraryAnalysisWork[]; lineage?: LibraryAnalysisCarried[];
};
export type LibraryAnalysisCounts = { total: number; outputs: number; led: number; participated: number; shared: number; graph_papers?: number };
export type LibraryAnalysisEstimate = { available: boolean; calls: number; total?: number; low?: number; high?: number; input_tokens?: number; output_tokens?: number };
export type LibraryAnalysisSummary = {
	id: string; status: 'running' | 'done' | 'failed'; created_at: number; finished_at: number | null;
	created_by: string; created_by_name?: string; paid_by?: string; conditions: LibraryAnalysisConditions; model_id: string;
	cost: number; tokens: number; pack_summary: LibraryAnalysisCounts; title: string; summary: string; error?: string;
};
export type LibraryAnalysis = LibraryAnalysisSummary & {
	report?: {
		title: string; summary: string; language: string; sections: LibraryAnalysisSection[];
		changes_since_previous: LibraryAnalysisSection; recommendations: LibraryAnalysisFinding[];
		position?: { strengths: LibraryAnalysisFinding[]; gaps: LibraryAnalysisFinding[] };
	};
	signals?: {
		trajectory: { subject?: 'group_papers' | 'shared_papers'; periods?: { period: string; outputs: number; themes: LibraryAnalysisTheme[] }[]; transitions?: LibraryAnalysisTransition[] };
		participated_to_led?: LibraryAnalysisCarried[] | null; led_to_participated?: LibraryAnalysisCarried[] | null;
		progress?: LibraryAnalysisProgress | null; citations?: LibraryAnalysisCitations;
		members: { member: string; name: string; shared: number; entities: string[]; distinctive: { entity: string; ratio: number }[] }[];
		papers: Record<string, { title: string; when: string; kind: 'output' | 'shared'; role?: LibraryOutputRole }>;
	};
};
export type LibraryAnalysisFacets = {
	tags: { name: string; count: number }[]; authors: { name: string; count: number }[];
	sharers: { user_id: string; name: string; count: number }[];
};
export type LibraryAnalysisPreview = {
	counts: LibraryAnalysisCounts; sections: LibraryAnalysisSectionKey[]; model_id: string | null;
	estimate: LibraryAnalysisEstimate; balance: number | null; over_budget: boolean; paid_by_name?: string; running: boolean;
};
const analysesPath = (groupId: string) => `/groups/${id(groupId)}/analyses`;
export const listGroupAnalyses = (token: string, groupId: string, facets = false) =>
	request<Items<LibraryAnalysisSummary> & { facets?: LibraryAnalysisFacets }>(token, `${analysesPath(groupId)}${facets ? '?facets=true' : ''}`);
export const previewGroupAnalysis = (token: string, groupId: string, conditions: LibraryAnalysisConditions, signal?: AbortSignal) =>
	request<LibraryAnalysisPreview>(token, `${analysesPath(groupId)}/preview`, { method: 'POST', body: JSON.stringify({ conditions }), signal });
/** Rejected with code `over_budget` (detail: estimate, balance) unless confirmed. */
export const startGroupAnalysis = (token: string, groupId: string, conditions: LibraryAnalysisConditions, confirm = false) =>
	request<LibraryAnalysisSummary>(token, analysesPath(groupId), { method: 'POST', body: JSON.stringify({ conditions, confirm }) });
export const getGroupAnalysis = (token: string, groupId: string, analysisId: string, signal?: AbortSignal) =>
	request<LibraryAnalysis>(token, `${analysesPath(groupId)}/${id(analysisId)}`, { signal });
export const deleteGroupAnalysis = (token: string, groupId: string, analysisId: string) =>
	request<void>(token, `${analysesPath(groupId)}/${id(analysisId)}`, { method: 'DELETE' });
/** An AI guide asked for while adding a paper: started (after parsing), skipped with a reason, or already there. */
export type LibraryGuideStart = { guide?: 'started' | 'skipped' | 'ready'; guide_reason?: 'no_model' | 'insufficient_balance' | 'group_funding_required' };
export const shareToGroup = (token: string, groupId: string, input: { paper_id: string; note: string; include_translations: boolean; include_annotations: boolean; tags?: string[]; duplicate_policy?: 'confirm' | 'add'; supplement_ids?: string[];
	/** Attribute the share to another member; it is also added to their bookshelf. */
	sharer_id?: string;
	/** Start my AI guide on the paper; the share fills in when it finishes. */
	auto_guide?: boolean;
	/** Links shown with the paper in the group, such as the group's WeChat article. */
	links?: string[] }) =>
	request<LibraryGroupShare & LibraryGuideStart>(token, `/groups/${id(groupId)}/shares`, { method: 'POST', body: JSON.stringify(input) });
export const addGroupOutput = (token: string, groupId: string, input: Parameters<typeof shareToGroup>[2] & LibraryOutputChanges) =>
	request<LibraryGroupShare & LibraryGuideStart>(token, `/groups/${id(groupId)}/outputs`, { method: 'POST', body: JSON.stringify(input) });
export type LibraryGroupUpload = Partial<LibraryUploadCitationRepair> & {
	collection: 'shared' | 'output'; article_type?: string; role?: LibraryOutputRole; published?: string; tags?: string[]; note?: string;
	sharer_id?: string; auto_guide: boolean; duplicate_policy?: 'confirm' | 'add';
	/** Links shown with the paper in the group, such as the group's WeChat article. */
	links?: string[];
};
/** A PDF straight into the group; it never appears on my bookshelves. The fields travel as query parameters. */
export function uploadToGroup(token: string, groupId: string, file: File, input: LibraryGroupUpload, onProgress?: (fraction: number) => void) {
	const body = new FormData(); body.append('file', file);
	const query = new URLSearchParams();
	if (input.tags?.length === 0) query.set('tags_edited', 'true');
	for (const [key, value] of Object.entries(input)) {
		if (Array.isArray(value)) value.forEach((item) => query.append(key, item));
		else if (value !== undefined && value !== '') query.set(key, String(value));
	}
	return uploadBody<LibraryGroupShare & LibraryGuideStart>(token, `/groups/${id(groupId)}/upload?${query}`, body, onProgress);
}
export const revokeGroupShare = (token: string, shareId: string) => request<void>(token, `/groups/shares/${id(shareId)}`, { method: 'DELETE' });
/** The paper this member reads for a share: their own copy of the same PDF, or a private reading entry kept in the group space. */
export const openGroupShare = (token: string, shareId: string) =>
	request<Pick<LibraryPaper, 'id'>>(token, `/groups/shares/${id(shareId)}/library?identity_only=true`, { method: 'POST' });
/** Add a shared paper to my own bookshelf; `already` when I own the same PDF. Notes and progress stay. */
export const saveShareToLibrary = (token: string, shareId: string, folderId: string | null) =>
	request<LibraryPaper & { already: boolean }>(token, `/groups/shares/${id(shareId)}/save`, { method: 'POST', body: JSON.stringify({ folder_id: folderId }) });
export const addShareComment = (token: string, shareId: string, input: { content: string; parent_id?: string | null; page_index?: number | null; quote?: string | null; mentions?: string[] }) =>
	request<LibraryGroupComment>(token, `/groups/shares/${id(shareId)}/comments`, { method: 'POST', body: JSON.stringify(input) });
export const deleteShareComment = (token: string, commentId: string) => request<void>(token, `/groups/comments/${id(commentId)}`, { method: 'DELETE' });
export const getPaperDiscussion = (token: string, paperId: string) =>
	request<Items<LibraryDiscussion> & { groups: LibraryGroup[] }>(token, `/papers/${id(paperId)}/discussion`);
export type LibraryDiscussion = LibraryGroupShare & { group_name: string; comments: LibraryGroupComment[] };
export const listResearchGroupOverview = (token: string, query = '', offset = 0, limit = 30) =>
	request<{ items: ResearchGroupOverviewItem[]; total: number }>(token, `/admin/research-groups?${new URLSearchParams({ query, offset: String(offset), limit: String(limit) })}`);
export const setGroupMainManager = (token: string, groupId: string, userId: string) =>
	request<{ manager_ids: string[]; main_manager_id: string | null }>(token, `/admin/groups/${id(groupId)}/main-manager/${id(userId)}`, { method: 'PUT' });
export const setGroupMemberIdentity = (token: string, groupId: string, memberId: string, identity: string) =>
	request<ResearchGroupMembership>(token, `/admin/groups/${id(groupId)}/members/${id(memberId)}/identity`, {
		method: 'PATCH', body: JSON.stringify({ identity })
	});
const adminResearchGroup = (groupId: string) => `/admin/research-groups/${id(groupId)}`;
export const getResearchGroupOptions = (token: string) =>
	request<Items<{ value: string; label: string }>>(token, '/admin/research-groups/options');
/** A new group enabled as a research group with its PI (made a member, manager and identity PI) and first members. */
export const createResearchGroup = (token: string, input: ResearchGroupDetails & { pi_id: string; user_ids: string[] }) =>
	request<ResearchGroupDetail>(token, '/admin/research-groups', { method: 'POST', body: JSON.stringify(input) });
export const getResearchGroupDetail = (token: string, groupId: string) =>
	request<ResearchGroupDetail>(token, adminResearchGroup(groupId));
/** Enabling a group without a PI needs `pi_id`; an enabled group without a PI cannot be saved. */
export const updateResearchGroup = (token: string, groupId: string,
	patch: Partial<ResearchGroupDetails> & { enabled?: boolean; pi_id?: string }) =>
	request<ResearchGroupDetail>(token, adminResearchGroup(groupId), { method: 'PATCH', body: JSON.stringify(patch) });
/** Direct add: members at once. */
export const addResearchGroupMembers = (token: string, groupId: string, userIds: string[]) =>
	request<ResearchGroupDetail>(token, `${adminResearchGroup(groupId)}/members`, { method: 'POST', body: JSON.stringify({ user_ids: userIds }) });
/** The PI cannot be removed until another member is made PI. */
export const removeResearchGroupMember = (token: string, groupId: string, userId: string) =>
	request<ResearchGroupDetail>(token, `${adminResearchGroup(groupId)}/members/${id(userId)}`, { method: 'DELETE' });
export const setResearchGroupRole = (token: string, groupId: string, userId: string, role: LibraryGroupRole) =>
	request<ResearchGroupDetail>(token, `${adminResearchGroup(groupId)}/members/${id(userId)}/role`, { method: 'PUT', body: JSON.stringify({ role }) });
/** Applications on the users' behalf; the group's managers or an administrator approve or decline them. */
export const requestResearchGroupJoins = (token: string, groupId: string, userIds: string[]) =>
	request<ResearchGroupDetail>(token, `${adminResearchGroup(groupId)}/join-requests`, { method: 'POST', body: JSON.stringify({ user_ids: userIds }) });
export const decideResearchGroupJoin = (token: string, groupId: string, requestId: string, approve: boolean) =>
	request<ResearchGroupDetail>(token, `${adminResearchGroup(groupId)}/join-requests/${id(requestId)}`, { method: 'POST', body: JSON.stringify({ approve }) });
export const saveBibliography = (token: string, paperId: string, bib: LibraryBib) =>
	request<LibraryPaper>(token, `/papers/${id(paperId)}/bibliography`, { method: 'PUT', body: JSON.stringify({ bib }) });
export const addPaperLink = (token: string, paperId: string, url: string) =>
	request<{ link: LibraryLink; links: LibraryLink[] }>(token, `/papers/${id(paperId)}/links`, { method: 'POST', body: JSON.stringify({ url }) });
export const deletePaperLink = (token: string, paperId: string, linkId: string) =>
	request<{ links: LibraryLink[] }>(token, `/papers/${id(paperId)}/links/${id(linkId)}`, { method: 'DELETE' });
export type LibraryRelatedPaper = { id: string; title: string; year?: number | null; venue?: string; authors?: string };
export const getRelatedPapers = (token: string, paperId: string) =>
	request<{ cites: LibraryRelatedPaper[]; cited_by: LibraryRelatedPaper[]; references: number }>(token, `/papers/${id(paperId)}/related`);
export const citationFormats = ['bibtex', 'ris', 'csljson', 'gbt7714', 'apa'] as const;
async function citationDownload(response: Response, format: (typeof citationFormats)[number]) {
	if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${response.status})`); }
	const name = /filename="?([^";]+)"?/.exec(response.headers.get('content-disposition') ?? '')?.[1] ?? `library.${format}`;
	return { blob: await response.blob(), name };
}
export async function exportCitations(token: string, paperIds: string[], format: (typeof citationFormats)[number]) {
	const response = await fetch(`${endpoint}/export`, { method: 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ paper_ids: paperIds, format }) });
	return citationDownload(response, format);
}
export const getGroupShare = (token: string, shareId: string) =>
	request<LibraryGroupShare & { can_edit: boolean }>(token, `/groups/shares/${id(shareId)}`);
export const getGroupShareCitation = (token: string, shareId: string) =>
	request<{ formats: Record<string, string> }>(token, `/groups/shares/${id(shareId)}/citation`);
export async function exportGroupShareCitation(token: string, shareId: string, format: (typeof citationFormats)[number]) {
	const response = await fetch(`${endpoint}/groups/shares/${id(shareId)}/citation?format=${format}`, { headers: { Authorization: `Bearer ${token}` } });
	return citationDownload(response, format);
}
export const updateGroupShare = (token: string, shareId: string, patch: LibraryShareChanges & LibraryOutputChanges) =>
	request<LibraryGroupShare>(token, `/groups/shares/${id(shareId)}`, { method: 'PATCH', body: JSON.stringify(patch) });
export type LibraryNotification = {
	id: string; kind: 'mention' | 'reply' | 'proposal' | 'share' | 'output' | 'join_request' | 'request_decided' | 'request_replied';
	group_id: string; group_name: string; actor_name: string | null; share_id: string | null;
	title: string; available: boolean; excerpt: string; page_index: number | null; created_at: number; read: boolean;
	/** Request messages: the decision, or `other` for a reply without one. */
	outcome?: 'approved' | 'rejected' | 'stale' | 'pending' | 'other';
};
export const listLibraryNotifications = (token: string, unread = false, signal?: AbortSignal) =>
	request<Items<LibraryNotification> & { unread: number }>(token, `/notifications?unread=${unread}`, { signal });
export const markLibraryNotificationsRead = (token: string, ids?: string[]) =>
	request<{ updated: number }>(token, '/notifications/read', { method: 'POST', body: JSON.stringify({ ids: ids ?? null }) });
export type LibraryGuideEstimate = {
	pages: number; reusable?: number; available: boolean; page_cost?: number; paper_cost?: number;
	graph_cost?: number | null; total?: number; low?: number; high?: number; samples?: number; citation_repair_cost?: number;
};
export type LibraryUploadGuideEstimate = {
	estimate: LibraryGuideEstimate;
	model_id: string | null;
	model_name: string | null;
	payer_name: string | null;
	citation_repair_cost_per_pdf?: number;
};
export type LibraryUploadCitationRepair = { citation_repair_model_id: string; citation_repair_budget: number };
export const estimateUploadGuide = (token: string, pages: number[], groupId: string, signal: AbortSignal) =>
	request<LibraryUploadGuideEstimate>(token, '/papers/upload-estimate', {
		method: 'POST', body: JSON.stringify({ pages, ...(groupId ? { group_id: groupId } : {}) }), signal
	});
export type LibraryGuideSection = { title: string; content: string };
export type LibraryGuideRecord = {
	sections: LibraryGuideSection[]; model_id: string; source_version?: string; target_language: string; mode?: string; cost: number;
	pages: number[]; failed_pages: number[]; created_at: number;
};
type LibraryJobSnapshot = Pick<LibraryJob, 'id' | 'status' | 'result' | 'error' | 'model_id' | 'created_at' | 'updated_at' | 'retry_graph'>;
export type LibraryGuideStatus = {
	guide: LibraryGuideRecord | null; job: LibraryJobSnapshot | null; graph: LibraryJobSnapshot | null;
	summary: string | null; estimate: LibraryGuideEstimate; model_id: string | null; target_language: string;
	balance?: number | null;
};
export type LibraryGuideQuote = {
	estimate: LibraryGuideEstimate; balance: number | null; over_budget: boolean; paid_by_name?: string;
};
export const getGuideStatus = (token: string, paperId: string, modelId?: string | null, signal?: AbortSignal) =>
	request<LibraryGuideStatus>(token, `/papers/${id(paperId)}/guide${modelId ? `?model_id=${id(modelId)}` : ''}`, { signal });
export const estimateGuide = (token: string, paperId: string, options: {
	model_id: string; reasoning_effort?: string | null; target_language: string;
	glossary_tables_off: string[]; personal_glossary: boolean; page_indices: number[] | null
}, signal?: AbortSignal) =>
	request<LibraryGuideQuote>(token, `/papers/${id(paperId)}/guide/estimate`,
		{ method: 'POST', body: JSON.stringify(options), signal });
export type LibraryMaterial = {
	index: number; page_index: number; kind: 'figure' | 'table' | 'algorithm' | 'formula'; label: string;
	bbox: number[]; text: string; translation: string; caption: string; caption_translation: string;
	language?: string; caption_language?: string;
	id?: string; region_id?: string; page_id?: string; caption_region_id?: string;
	caption_bbox?: number[]; caption_page_index?: number; crop_available?: boolean;
	bbox_source?: string; geometry_version?: string; geometry_status?: 'verified' | 'page_only';
};
export const listMaterials = (token: string, paperId: string, signal?: AbortSignal) =>
	request<Items<LibraryMaterial>>(token, `/papers/${id(paperId)}/materials`, { signal });
/** A material's crop as an object URL; the caller revokes it. */
export async function materialImage(token: string, paperId: string, index: number, signal?: AbortSignal, cropVersion?: string, original = false) {
	const params = new URLSearchParams();
	if (cropVersion) params.set('crop_version', cropVersion);
	if (original) {
		params.set('original', 'true');
		params.set('render', 'rgb1');
	}
	const version = params.size ? `?${params}` : '';
	const response = await fetch(`${endpoint}/papers/${id(paperId)}/materials/${index}/image${version}`, { headers: { Authorization: `Bearer ${token}` }, signal });
	if (!response.ok) throw new Error(`Request failed (${response.status})`);
	return URL.createObjectURL(await response.blob());
}
export type LibraryReference = {
	label: string; number: number | null; text: string; page_index: number; title?: string; authors?: string;
	venue?: string; year?: string; doi?: string; abstract?: string; cited_by_count?: number;
	index?: number; abstract_source?: string; abstract_url?: string; abstract_checked_at?: number; abstract_ai_retry_at?: number;
	abstract_pending?: boolean; abstract_lookup_after?: number;
};
export type LibraryCitationStyle = 'superscript' | 'bracketed' | 'parenthesized' | 'author-year';
export const listReferences = (token: string, paperId: string, signal?: AbortSignal) =>
	request<Items<LibraryReference> & { citation_styles?: LibraryCitationStyle[] }>(token, `/papers/${id(paperId)}/references`, { signal });
export const getReferenceAbstracts = (token: string, paperId: string, indices: number[], signal?: AbortSignal) =>
	request<Items<LibraryReference> & { retry_after?: number }>(token, `/papers/${id(paperId)}/references/abstracts?indices=${indices.join(',')}`, { signal });
export type LibraryCitationCounts = { cited_by_count?: number; references_count?: number; checked_at?: number };
export const getPaperCitation = (token: string, paperId: string, signal?: AbortSignal) =>
	request<{ formats: Record<(typeof citationFormats)[number], string> }>(token, `/papers/${id(paperId)}/citation`, { signal });
/** Free refresh by the paper's own DOI or title: published details and citation counts; edited fields stay. */
export const refreshBibliography = (token: string, paperId: string) =>
	request<{ found: boolean; source: string | null; changed: string[]; paper: LibraryPaper }>(token, `/papers/${id(paperId)}/bibliography/refresh`, { method: 'POST' });
export type LibraryGraphScope = { folder_id?: string | null; group_id?: string; tags?: string[]; favorite?: boolean; query?: string;
	author?: string; sharer?: string[]; days?: number | null; collection?: LibraryGroupCollection; role?: LibraryOutputRole; article_type?: LibraryArticleType };
/** With `group_id` the graph maps the group's active shares: `paper_ids` are share IDs and items
 * carry `share_id` with an empty `viewer_url`, because they open through the share. */
export type LibraryGraphProof = { source_id: string; paper_id: string; share_id?: string; title: string; page: number; quote: string; viewer_url: string };
export type LibraryGraphNode = { id: string; name: string; name_detail?: string; kind: string; paper_ids: string[]; entity_type?: string; aliases?: string[];
	community?: number; evidence?: LibraryGraphProof[]; role?: LibraryOutputRole };
export type LibraryGraphEdge = { id: string; source: string; target: string; kind: string; label?: string; weight: number;
	evidence?: LibraryGraphProof[]; sources?: LibraryGraphProof[] };
export type LibraryGraphCommunity = { id: number; label: string; size: number; entities: string[]; paper_ids: string[] };
export type LibraryGraphIndexStatus = { status: string; indexed_blocks: number; total_blocks: number; model_id: string };
export type LibraryGraphData = {
	nodes: LibraryGraphNode[]; edges: LibraryGraphEdge[]; communities?: LibraryGraphCommunity[];
	papers: Array<{ id: string; title: string; url: string; share_id?: string; graph_ready: boolean; year: number | null; role?: LibraryOutputRole;
		venue: string; authors: Array<{ id: string; name: string }>; keywords: string[];
		related: Array<{ paper_id: string; shared_references: number }> }>;
	summary: { total_papers: number; shown_papers: number; graph_papers: number; total_nodes: number; total_edges: number; truncated: boolean;
		semantic_index?: LibraryGraphIndexStatus };
};
export const getLibraryGraph = (token: string, paperIds: string[], scope: LibraryGraphScope, signal?: AbortSignal) =>
	request<LibraryGraphData>(token, '/graph', { method: 'POST', signal,
		body: JSON.stringify({ ...scope, paper_ids: paperIds, include_semantic_index: false }) });
export const getLibraryGraphIndexStatus = (token: string, paperIds: string[], scope: LibraryGraphScope, signal?: AbortSignal) =>
	request<LibraryGraphIndexStatus>(token, '/graph/index-status', { method: 'POST', signal,
		body: JSON.stringify({ ...scope, paper_ids: paperIds }) });

/** Supplementary materials (补充材料): files of any type next to a paper or a group share. */
export type LibrarySupplementKind = 'video' | 'audio' | 'image' | 'pdf' | 'document' | 'data' | 'archive' | 'code' | 'other';
export type LibrarySupplementProcessing = 'index' | 'archive';
export type LibrarySupplement = {
	id: string; name: string; size: number; mime: string; kind: LibrarySupplementKind; note: string;
	category?: 'wechat' | null;
	preview: 'video' | 'audio' | 'image' | 'pdf' | null;
	added_at: number; added_by: string | null; added_by_name?: string; paper_id?: string | null;
	processing: LibrarySupplementProcessing;
	state?: LibraryProcessing;
	/** Seconds of a video or audio file, once measured; null when unknown. */
	duration?: number | null;
};
/** File counts and total size, independent of indexing. */
export type LibrarySupplementCounts = Record<'data' | 'videos' | 'wechat', number>;
export type LibrarySupplementSummary = {
	tabs?: LibrarySupplementCounts;
	count: number; size: number; kinds: Partial<Record<LibrarySupplementKind, number>>;
};
export type LibrarySupplementOwner = { paperId: string } | { shareId: string };
const supplementPath = (owner: LibrarySupplementOwner) =>
	'paperId' in owner ? `/papers/${id(owner.paperId)}/supplements` : `/groups/shares/${id(owner.shareId)}/supplements`;
export const listSupplements = (token: string, owner: LibrarySupplementOwner, { filesOnly = false, signal }: { filesOnly?: boolean; signal?: AbortSignal } = {}) =>
	request<Items<LibrarySupplement> & { can_edit: boolean; can_remove?: boolean }>(token, supplementPath(owner) + (filesOnly ? '?files_only=true' : ''), { signal });
/** Media elements authenticate with the session cookie, so this URL works in <video src> and links. */
export const supplementUrl = (owner: LibrarySupplementOwner, supplementId: string, download = false) =>
	`${endpoint}${supplementPath(owner)}/${id(supplementId)}/content${download ? '?download=true' : ''}`;
export const renameSupplement = (token: string, owner: LibrarySupplementOwner, supplementId: string, name: string) =>
	request<LibrarySupplement>(token, `${supplementPath(owner)}/${id(supplementId)}`, { method: 'PATCH', body: JSON.stringify({ name }) });
export const removeSupplement = (token: string, owner: LibrarySupplementOwner, supplementId: string) =>
	request<void>(token, `${supplementPath(owner)}/${id(supplementId)}`, { method: 'DELETE' });
/** Streams the file as the raw request body, reporting upload progress (0–1). */
export function uploadSupplement(token: string, owner: LibrarySupplementOwner, file: File,
	onProgress: (fraction: number) => void = () => {}, signal?: AbortSignal, processing?: LibrarySupplementProcessing, category?: 'wechat') {
	return uploadBody<LibrarySupplement>(token, `${supplementPath(owner)}?${new URLSearchParams({ name: file.name, ...(processing ? { processing } : {}), ...(category ? { category } : {}) })}`, file, onProgress, signal);
}
function uploadBody<T>(token: string, path: string, body: File | FormData, onProgress?: (fraction: number) => void, signal?: AbortSignal) {
	return new Promise<T>((resolve, reject) => {
		const xhr = new XMLHttpRequest();
		xhr.open('POST', endpoint + path);
		xhr.setRequestHeader('Authorization', `Bearer ${token}`);
		if (body instanceof File) xhr.setRequestHeader('X-File-Size', String(body.size));
		xhr.responseType = 'json';
		xhr.upload.onprogress = (event) => { if (event.lengthComputable && event.total) onProgress?.(event.loaded / event.total); };
		xhr.onload = () => {
			if (xhr.status >= 200 && xhr.status < 300) return resolve(xhr.response);
			const detail = xhr.response?.detail;
			reject(Object.assign(new Error(readChatErrorMessage(xhr.response, `Request failed (${xhr.status})`)), { status: xhr.status, code:detail?.code, detail }));
		};
		xhr.onerror = () => reject(new Error('Upload failed'));
		xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));
		if (signal?.aborted) return reject(new DOMException('Upload cancelled', 'AbortError'));
		const abort = () => xhr.abort();
		signal?.addEventListener('abort', abort, { once: true });
		xhr.onloadend = () => signal?.removeEventListener('abort', abort);
		xhr.send(body);
	});
}
