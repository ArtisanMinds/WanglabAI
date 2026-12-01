import { libraryResponse, request, type LibraryConversationItem, type LibraryConversationTarget } from './index';
import { formatFileSize } from '$lib/utils';
import type { i18n as I18n } from 'i18next';

export type WritingCollaborator = { user_id: string; name: string | null };
export type ProjectRow = { id: string; title: string; group_id: string | null; owner_id: string; owner_name: string | null; size_bytes: number; updated_at: number; shared?: boolean; shared_with?: WritingCollaborator[] };
export type TrashedProject = ProjectRow & { deleted_at: number };
export type Source = { path: string; content: string | null; revision: number; size_bytes?: number };
export type WritingChangeFile = { path: string; previous_path: string | null; binary: boolean; directory: boolean; tag?: string | null };
export type WritingChange = {
	id: string; created_at: number | null;
	action: 'legacy' | 'add' | 'edit' | 'rename' | 'delete' | 'restore' | 'project_created' | 'project_cloned' | 'project_renamed' | 'project_moved' | 'project_trashed' | 'project_restored';
	actors: { id: string; name: string | null }[]; files: WritingChangeFile[];
	context?: { previous_title?: string; title?: string; group_id?: string; line_authors?: Record<'before' | 'after', [number, number, string][]> } | null;
};
export type WritingChangeDetail = WritingChange & {
	selected: (WritingChangeFile & { before: string | null; after: string | null; diff: string[]; too_large: boolean; restore_path: string | null; revision: number | null }) | null;
};
export type WritingTemplate = {id: string; name: string; updated_at?: string; keywords?: string[]; group?: string};
export type Figure = { path: string; revision: number; size_bytes: number; download_only?: boolean };
export type SavedFile = {path: string; revision: number; size_bytes: number; updated_at: number};
export type WritingProject = ProjectRow & { members: string[]; files: Source[]; figures: Figure[]; folders?: string[]; entry?: string | null; editable: boolean; annotation_counts?: Record<string, number> };
export type WritingShareUser = { user_id: string; name: string; email: string };
export type WritingSharePermission = 'edit' | 'read';
export type WritingShareSelection = WritingShareUser & { status: 'pending' | 'accepted'; permission: WritingSharePermission };
export type WritingRevision = { revision: number; created_at: number | null; size_bytes: number; tag: string | null };
export type WritingComparison = { before: string | null; after: string | null; diff: string[]; too_large: boolean };
export type WritingInvitation = {
	id: string;
	project_id: string;
	project_title: string;
	owner_id: string;
	owner_name: string | null;
	group_id: string | null;
	expires_at: number | null;
};
export type WritingInvitationDecision = { project_id: string; project_title: string; name: string; status: 'accepted' | 'rejected' };
export type WritingLimits = {
	upload_bytes: number;
	edit_bytes: number;
};
const sizeMessages = {
	upload_bytes: 'Uploads can be up to {{limit}}',
	archive_expansion: 'The ZIP archive expands beyond {{limit}}',
	edit_bytes: 'Source file {{path}} exceeds the {{limit}} editing limit',
	compile_bytes: 'Project files exceed the {{limit}} compilation limit',
	compile_output_bytes: 'Compiler output exceeds the {{limit}} limit',
	lint_bytes: 'Source file {{path}} exceeds the {{limit}} proofreading limit',
	personal_space: 'Personal space has {{limit}} available. This change needs {{actual}}.',
	group_space: 'Research group space has {{limit}} available. This change needs {{actual}}.'
};
const countMessages = {
	zip_entries: 'A ZIP archive can contain up to {{limit}} entries',
	project_files: 'A project can contain up to {{limit}} files and folders',
	compile_files: 'Compilation supports up to {{limit}} project files'
};
const fileMessages = {
	unsupported_file: 'Unsupported project file {{path}}',
	source_encoding: 'Source file {{path}} must use UTF-8',
	figure_format: 'File {{path}} does not match its extension'
};
type WritingLimit = {
	code: 'writing_limit';
	kind: keyof typeof sizeMessages | keyof typeof countMessages;
	limit: number;
	actual: number;
	path?: string;
};
type WritingProblem = WritingLimit | { code: 'writing_file_error'; kind: keyof typeof fileMessages; path: string };
export function writingErrorMessage(error: unknown, i18n: I18n, path?: string) {
	const detail = (error as { detail?: WritingProblem } | null)?.detail;
	if (detail?.code === 'writing_file_error') return i18n.t(fileMessages[detail.kind], { path: detail.path });
	if (detail?.code === 'writing_limit') {
		if (detail.kind === 'zip_entries' || detail.kind === 'project_files' || detail.kind === 'compile_files')
			return i18n.t(countMessages[detail.kind], { limit: detail.limit });
		if (detail.kind === 'upload_bytes' && detail.path)
			return i18n.t('File {{path}} exceeds the {{limit}} upload limit', { path: detail.path, limit: formatFileSize(detail.limit) });
		return i18n.t(sizeMessages[detail.kind], {
			limit: formatFileSize(detail.limit), actual: formatFileSize(detail.actual), path: detail.path
		});
	}
	const message = i18n.t(error instanceof Error ? error.message : String(error));
	return path ? `${path}: ${message}` : message;
}
export const writingLimit = (kind: WritingLimit['kind'], limit: number, actual: number, path?: string) =>
	Object.assign(new Error('writing_limit'), { detail: { code: 'writing_limit', kind, limit, actual, path } });
export type LintKind = 'Spelling' | 'Grammar' | 'Punctuation' | 'Style' | 'Typography' | 'Other';
export type Lint = {
	rule: string;
	kind: LintKind;
	message: string;
	line: number;
	column: number;
	matched_text: string;
	span: { char_start: number; char_end: number };
	suggestions: string[];
};
const root = '/tex/projects';
const endpoint = (project: string) => root + '/' + encodeURIComponent(project);
const json = (method: string, body: unknown) => ({method, body: JSON.stringify(body)});
export const projects = (token: string, group: string) =>
	request<{items: ProjectRow[]; limits: WritingLimits}>(token, root + '?' + new URLSearchParams({
		include_storage: 'false', ...(group ? {group_id: group} : {})
	}));
export const project = (token: string, id: string) => request<WritingProject>(token, endpoint(id));
// Paths and revisions only; a changed source is read again when it is opened.
export const projectFiles = (token: string, id: string) => request<WritingProject>(token, endpoint(id) + '?contents=false');
export const cloneProject = (token: string, id: string) =>
	request<ProjectRow>(token, endpoint(id) + '/clone', {method: 'POST'});
export const source = (token: string, id: string, path: string) =>
	request<Source & { content: string }>(token, endpoint(id) + '/files?' + new URLSearchParams({ path }));
export type WritingAnnotation = {
	id: string; path: string; revision: number; start: number; end: number; quote: string;
	content: string; user_id: string; user_name: string | null; created_at: number;
};
export type AnnotationSelection = Pick<WritingAnnotation, 'path' | 'revision' | 'start' | 'end'>;
export const writingAnnotations = (token: string, id: string, path: string) =>
	request<{items: WritingAnnotation[]}>(token, endpoint(id) + '/annotations?' + new URLSearchParams({path}));
export const addWritingAnnotation = (token: string, id: string, anchor: AnnotationSelection, content: string) =>
	request<WritingAnnotation>(token, endpoint(id) + '/annotations', json('POST', {...anchor, content}));
export const deleteWritingAnnotation = (token: string, id: string, annotationId: string) =>
	request<{deleted: boolean}>(token, endpoint(id) + '/annotations/' + encodeURIComponent(annotationId), {method: 'DELETE'});
export const downloadSources = async (token: string, id: string, path?: string) =>
	(await libraryResponse(token, endpoint(id) + '/source.zip' + (path ? '?' + new URLSearchParams({path}) : ''))).blob();
const templateRoot = root + '/templates';
const templateEndpoint = (id: string) => templateRoot + '/' + encodeURIComponent(id);
export const templates = (token: string) => request<{items: WritingTemplate[]}>(token, templateRoot);
export const previewTemplate = (token: string, id: string) =>
	request<Pick<Source, 'path' | 'content'>>(token, templateEndpoint(id) + '/preview');
export const downloadTemplate = async (token: string, id: string) =>
	(await libraryResponse(token, templateEndpoint(id) + '/source.zip')).blob();
export function importProject(token: string, group: string, files: File[], directory: boolean) {
	const body = new FormData();
	if (directory) {
		for (const file of files) body.append('folder_files', file, file.webkitRelativePath);
	} else {
		body.append('file', files[0]);
	}
	if (group) body.append('group_id', group);
	return request<WritingProject>(token, root + '/import', {method: 'POST', body});
}
export const create = (token: string, title: string, group: string, template: string) =>
	request<WritingProject>(token, root, json('POST', {title, group_id: group || null, template_id: template}));
export const save = (token: string, id: string, file: Source) =>
	request<SavedFile>(token, endpoint(id) + '/files?brief=true', json('PUT', file));
export const previewFigure = async (token: string, id: string, figure: Figure, signal?: AbortSignal) =>
	(await libraryResponse(token, endpoint(id) + '/figures?' + new URLSearchParams({
		path: figure.path, revision: String(figure.revision)
	}), { signal })).blob();
export function uploadProjectFile(token: string, id: string, path: string, revision: number, file: File) {
	const body = new FormData();
	body.append('path', path); body.append('revision', String(revision)); body.append('file', file);
	return request<{file: Source | Figure; size_bytes: number; updated_at: number}>(
		token, endpoint(id) + '/files/upload', {method: 'PUT', body});
}
export const createFolder = (token: string, id: string, path: string) =>
	request<WritingProject>(token, endpoint(id) + '/folders', json('POST', {path}));
export const renameEntry = (token: string, id: string, path: string, newPath: string, revisions: Record<string, number>) =>
	request<WritingProject>(token, endpoint(id) + '/files', json('PATCH', {path, new_path: newPath, revisions}));
export const deleteEntry = (token: string, id: string, path: string, revisions: Record<string, number>) =>
	request<WritingProject>(token, endpoint(id) + '/files', json('DELETE', {path, revisions}));
export const projectSharing = (token: string, id: string, query: string, offset: number, limit: number) =>
	request<{ members: string[]; candidates: WritingShareUser[]; selected: WritingShareSelection[]; total: number }>(
		token, endpoint(id) + '/sharing?' + new URLSearchParams({ query, offset: String(offset), limit: String(limit) })
	);
export const shareProject = (token: string, id: string, members: string[], viewers: string[]) =>
	request<{members: string[]}>(token, endpoint(id) + '/sharing', json('PUT', {user_ids: members, viewer_ids: viewers}));
export const projectInvitations = (token: string) =>
	request<{ items: WritingInvitation[] }>(token, root + '/invitations');
export const respondToInvitation = (token: string, id: string, action: 'accept' | 'reject') =>
	request<{ project_id: string; status: 'accepted' | 'rejected' }>(
		token, root + '/invitations/' + encodeURIComponent(id) + '/' + action, { method: 'POST' }
	);
export const rename = (token: string, id: string, title: string) =>
	request<Pick<ProjectRow, 'title' | 'updated_at'>>(token, endpoint(id), json('PATCH', {title}));
export const remove = (token: string, id: string) => request(token, endpoint(id), {method: 'DELETE'});
export const moveProject = (token: string, id: string, group: string) =>
	request<Pick<ProjectRow, 'id' | 'group_id'>>(token, endpoint(id) + '/group', json('PATCH', { group_id: group }));
export const trashedProjects = (token: string, group: string) =>
	request<{ items: TrashedProject[]; limits: WritingLimits }>(token, root + '?' + new URLSearchParams({
		trashed: 'true', include_storage: 'false', ...(group ? { group_id: group } : {})
	}));
export const restoreProject = (token: string, id: string) =>
	request<{ restored: true }>(token, endpoint(id) + '/restore', { method: 'POST' });
export const permanentlyDeleteProject = (token: string, id: string) =>
	request<{ deleted: true }>(token, endpoint(id) + '/trash', { method: 'DELETE' });
export const projectChanges = (token: string, id: string, cursor?: string, signal?: AbortSignal) =>
	request<{ items: WritingChange[]; next_cursor: string | null }>(token, endpoint(id) + '/changes' +
		(cursor ? '?' + new URLSearchParams({ cursor }) : ''), { signal });
export const projectChange = (token: string, id: string, changeId: string, path?: string, signal?: AbortSignal) =>
	request<WritingChangeDetail>(token, endpoint(id) + '/changes/' + encodeURIComponent(changeId) +
		(path ? '?' + new URLSearchParams({ path }) : ''), { signal });
export const sourceHistory = (token: string, id: string, path: string, signal?: AbortSignal) =>
	request<{ items: WritingRevision[] }>(token, endpoint(id) + '/history?' + new URLSearchParams({ path }), { signal });
export const compareSourceRevisions = (token: string, id: string, path: string, base: number, target?: number, signal?: AbortSignal) =>
	request<WritingComparison>(token, endpoint(id) + '/history/compare?' + new URLSearchParams({
		path, base: String(base), ...(target ? { target: String(target) } : {})
	}), { signal });
export const tagSourceRevision = (token: string, id: string, path: string, revision: number, tag: string) =>
	request<{ path: string; revision: number; tag: string | null }>(token, endpoint(id) + `/history/${revision}/tag`,
		json('PUT', { path, tag }));
export const restoreSourceRevision = (token: string, id: string, source: Source, revision: number) =>
	request<SavedFile>(token, endpoint(id) + `/history/${revision}/restore`,
		json('POST', { path: source.path, revision: source.revision }));
const snapshot = (project: WritingProject, entry: string, wholeProject = false) => {
	const files = wholeProject ? [...project.files, ...(project.figures ?? [])] : project.files.filter(file => file.path === entry);
	return {entry, revisions: Object.fromEntries(files.map(file => [file.path, file.revision]))};
};
export async function projectPDF(token: string, item: WritingProject, entry: string, action: 'preview' | 'compile', previewKey = '', signal?: AbortSignal) {
	const response = await libraryResponse(token, endpoint(item.id) + '/tools/' + action, {
		...json('POST', {...snapshot(item, entry, true), preview_key: previewKey || null}), signal
	});
	if (response.status === 204) return null;
	return {blob: await response.blob(), key: response.headers.get('X-Preview-Key') ?? '', logKey: response.headers.get('X-Compile-Log')};
}
export const compile = (token: string, item: WritingProject, entry: string, key: string, signal?: AbortSignal) =>
	projectPDF(token, item, entry, 'compile', key, signal);
export const compileQueued = async (token: string, id: string, entry: string, signal?: AbortSignal) =>
	(await request<{queued: boolean}>(token, endpoint(id) + '/tools/compile?' + new URLSearchParams({entry}), {signal})).queued;
export const compilationLog = async (token: string, id: string, key: string) =>
	(await libraryResponse(token, endpoint(id) + '/compilation-logs/' + encodeURIComponent(key))).text();
type SyncPDFPosition = {page: number; x: number; y: number; left: number; bottom: number; width: number; height: number};
type SyncSourcePosition = {path: string; line: number; revision: number};
export const locateWritingPDF = (token: string, projectId: string, entry: string, key: string,
	position: Omit<SyncSourcePosition, 'revision'>, revision: number) =>
	request<{position: SyncPDFPosition | null}>(token, endpoint(projectId) + '/tools/synctex/pdf',
		json('POST', {entry, revisions: {[position.path]: revision}, preview_key: key, ...position}));
export const locateWritingSource = (token: string, item: WritingProject, entry: string, key: string,
	position: Pick<SyncPDFPosition, 'page' | 'x' | 'y'>) =>
	request<{position: SyncSourcePosition | null}>(token, endpoint(item.id) + '/tools/synctex/source',
		json('POST', {entry, revisions: Object.fromEntries(item.files.map(file => [file.path, file.revision])), preview_key: key, ...position}));
export const lint = (token: string, item: WritingProject, entry: string) =>
	request<{items: Lint[]}>(token, endpoint(item.id) + '/tools/lint', json('POST', snapshot(item, entry)));
export const readProofreading = (token: string, id: string, path: string, revision: number) =>
	request<{ items: Lint[] | null }>(token,
		endpoint(id) + '/tools/lint?' + new URLSearchParams({ path, revision: String(revision) }));
export const dismissProofreading = (token: string, id: string, { path, revision }: Pick<Source, 'path' | 'revision'>,
	{ rule, span }: Lint, action: 'skip' | 'dictionary') =>
	request<{ items: Lint[] }>(token, endpoint(id) + '/tools/lint/' + action, json('POST', { path, revision, rule, span }));
export type WritingDictionary = { words: string[]; editable: boolean };
const dictionaryEndpoint = (id: string) => endpoint(id) + '/tools/dictionaries/project';
export const readDictionary = (token: string, id: string) =>
	request<WritingDictionary>(token, dictionaryEndpoint(id));
export const changeDictionary = (token: string, id: string, method: 'POST' | 'DELETE', word: string) =>
	request<WritingDictionary>(token, dictionaryEndpoint(id), json(method, { word }));
export const openWritingConversation = (token: string, projectId: string, modelId?: string, fresh = false) =>
	request<LibraryConversationTarget>(token, endpoint(projectId) + '/conversation',
		json('POST', { ...(modelId ? { model_id: modelId } : {}), new: fresh }));
export const writingConversations = (token: string, projectId: string) =>
	request<{ items: LibraryConversationItem[] }>(token, endpoint(projectId) + '/conversations');
