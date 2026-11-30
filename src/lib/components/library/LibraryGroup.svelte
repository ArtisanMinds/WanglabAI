<script lang="ts">
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy } from 'svelte';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import ProfileImage from '$lib/components/chat/Messages/ProfileImage.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import LibraryIcon from '$lib/components/icons/ArchiveBox.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import UserGroup from '$lib/components/icons/UserGroup.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import LibraryTagEditor from './LibraryTagEditor.svelte';
	import ChatBubbles from '$lib/components/icons/ChatBubbles.svelte';
	import LibraryTagList from './LibraryTagList.svelte';
	import GraphIcon from '$lib/components/icons/PaperGraph.svelte';
	import HistoryIcon from '$lib/components/icons/ClockRotateRight.svelte';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import { authorSummary, publicationDate } from '$lib/utils/library';
	import InfoCircle from '$lib/components/icons/InfoCircle.svelte';
	import LibraryPaperInfoDialog from './LibraryPaperInfoDialog.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Badge from '$lib/components/common/Badge.svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import LibraryShareDialog from './LibraryShareDialog.svelte';
	import LibraryListToolbar from './LibraryListToolbar.svelte';
	import LibraryWorkspaceHeading from './LibraryWorkspaceHeading.svelte';
	import LibraryTagFilter from './LibraryTagFilter.svelte';
	import MultiSelect from '$lib/components/common/MultiSelect.svelte';
	import LibraryStatusDot from './LibraryStatusDot.svelte';
	import LibraryTranslationProgress from './LibraryTranslationProgress.svelte';
	import LibraryActivity from './LibraryActivity.svelte';
	import type { LibraryWork } from '$lib/apis/library';
	import LibrarySupplementBadge, { summarize } from './LibrarySupplementBadge.svelte';
	import LibrarySaveShareDialog from './LibrarySaveShareDialog.svelte';
	import LibraryWeekPeriod from './LibraryWeekPeriod.svelte';
	import LibraryGroupTerms from './LibraryGroupTerms.svelte';
	import { openAnalysis } from './LibraryGroupAnalysis.svelte';
	import LibraryGraph from './LibraryGraph.svelte';
	import LibraryDayHeader from './LibraryDayHeader.svelte';
	import LibraryTimeline from './LibraryTimeline.svelte';
	import LibraryGroupLog, { logFieldLabels, logValue } from './LibraryGroupLog.svelte';
	import LibrarySupplementDialog from './LibrarySupplementDialog.svelte';
	import LibraryOutputFields, { authorMarks } from './LibraryOutputFields.svelte';
	import LibraryOutputTag, { outputRoleLabels } from './LibraryOutputTag.svelte';
	import { Paperclip } from 'lucide-svelte';
	import Clip from '$lib/components/icons/Clip.svelte';
	import { formatFileSize } from '$lib/utils';
	import {
		addGroupMembers, getResearchGroup, listGroupMembers,
		listGroupShares, listPapers, libraryArticleTypes, type LibraryArticleType, memberIdentities, openGroupShare, removeGroupMember, retryGroupShareGuide,
		revokeGroupShare, searchGroupCandidates, updateGroupMember, updateGroupMemberRole, updateGroupShare,
		updateShareVersion, listShareRequests, submitShareRequest, decideShareRequest, listJoinRequests, decideJoinRequest,
		type LibraryGroup, type LibraryGroupMember, type LibraryJoinRequest, type LibraryRequestDecision, type LibraryRequestReply,
		type LibraryGlossaryTable, type LibraryGroupShare, type LibraryMemberProfile,
		type LibraryShareRequest, type LibraryShareChanges, type LibrarySupplement, type LibraryOutputRole, type LibraryOutputChanges,
		type LibraryAuthorMark, type LibraryGroupCollection, type LibraryShareRequestValues
	} from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let groupId: string;
	export let groups: LibraryGroup[] = [];
	export let currentUserId = '';
	export let onChanged: () => void = () => {};
	export let onPaperOpened: (id: string) => void = () => {};
	export let initialTab: 'papers' | 'overview' | 'members' | 'terms' | 'requests' = 'papers';
	export let tab = initialTab;
	/** The library sidebar shows the sections, tags, sharers and shared space on wide screens. */
	export let sidebar = false;
	export let selectedTags: string[] = [];
	export let sharers: string[] = [];
	export let tagOptions: { name: string; count: number }[] = [];
	export let sharerOptions: { user_id: string; name: string; count: number }[] = [];

	let group: LibraryGroup | null = null;
	let days: number | null = null;
	let shares: LibraryGroupShare[] = [];
	let members: LibraryGroupMember[] = [];
	let query = '';
	let appliedQuery = '';
	type SharePage = Awaited<ReturnType<typeof listGroupShares>>;
	let browsingPage: { scope: string; page: SharePage } | undefined;
	let displayedScope = '';
	let searchController: AbortController | undefined;
	let busy = true;
	let opening = '';
	let showShare = false;
	let showGraph = false;
	let graphShare: LibraryGroupShare | null = null;
	let graphTags: string[] = [];
	let graphAuthor = '';
	let graphSharers: string[] = [];
	let graphQuery = '';
	let graphArticleType: LibraryArticleType | '' = '';
	let graphDays: number | null = null;
	let graphCollection: LibraryGroupCollection = 'shared';
	let graphRole: LibraryOutputRole | '' = '';
	let historyShare: LibraryGroupShare | null = null;
	let supplementsShare: LibraryGroupShare | null = null;
	let showSupplements = false;
	let showHistory = false;
	let savingShare: LibraryGroupShare | null = null;
	let showSave = false;
	let removing: LibraryGroupShare | null = null;
	let confirmRemove = false;
	let removingMember: LibraryGroupMember | null = null;
	let confirmRemoveMember = false;
	let editing: LibraryGroupMember | null = null;
	let profile: LibraryMemberProfile = {};
	let showProfile = false;
	let showAdd = false;
	let candidateQuery = '';
	let candidates: { user_id: string; name: string; email: string }[] = [];
	let candidateTimer: ReturnType<typeof setTimeout> | null = null;
	let candidateRequest: AbortController | null = null;
	let glossaries: LibraryGlossaryTable[] = [];
	let saving = false;
	let articleType = '';
	let articleTypes: LibraryArticleType[] = [];
	let authorOptions: { name: string; count: number }[] = [];
	let author = '';
	let collection: 'shared' | 'output' | '' = '';
	let role: LibraryOutputRole | '' = '';
	let shareSort: 'newest' | 'oldest' = 'newest';
	let shareView: 'list' | 'timeline' = 'timeline';
	let shareDayCounts: Record<string, number> = {};
	let shareTotal = 0;
	let shareOffset = 0;
	let shareStart = 0;
	let sharesBusy = false;
	let sharesRefreshing = false;
	let editingShare: LibraryGroupShare | null = null;
	let editTags: string[] = [];
	let editNote = '';
	let editShareTime = '';
	let editAuthors: LibraryAuthorMark[] = [];
	let editMembers: number[] = [];
	let editRole: LibraryOutputRole | '' = '';
	let editPublished = '';
	let showEdit = false;
	let updating: LibraryGroupShare | null = null;
	let showVersion = false;
	let versionPaperId = '';
	let ownPapers: { value: string; label: string }[] = [];
	let selectedVersionPaper: { value: string; label: string } | undefined;
	let versionQuery = '';
	let versionLoadedQuery = '';
	let versionPage = 0;
	let versionHasMore = false;
	let versionBusy = false;
	let versionSearch: AbortController | undefined;
	let shareRequests: LibraryShareRequest[] = [];
	let requestsBusy = false;
	let requestsError = '';
	let requestDecision = '';
	let requestsLoad = 0;
	let requestsView: 'requests' | 'log' = 'requests';
	let joinRequests: LibraryJoinRequest[] = [];
	let joinDecision = '';
	// Optional replies to requesters, by request id.
	let replies: Record<string, string> = {};
	const requestStatus = { pending: 'Awaiting review', approved: 'Approved', rejected: 'Rejected', stale: 'Outdated request' };
	const decidedBy: Record<string, string> = { approved: '{{name}} approved', rejected: '{{name}} rejected', joined: 'Added directly' };
	$: versionOptions = selectedVersionPaper && !ownPapers.some(item => item.value === selectedVersionPaper?.value)
		? [selectedVersionPaper, ...ownPapers] : ownPapers;
	let loadedTab = '';
	export let active = true;
	let showInfo = false;
	let infoShareId = '';
	let activity: LibraryActivity;
	let retryingShare = '';
	$: if (!active) { showGraph = false; showSupplements = false; showHistory = false; showProfile = false; showInfo = false; }
	export function supplementSummary(id: string) { return shares.find(s => s.id === id)?.supplement_summary; }
	export function refreshPapers(offset = shareStart, quiet = false) {
		browsingPage = undefined;
		return searchShares(false, offset, quiet);
	}
	function updateActivity(jobs: LibraryWork, changed: boolean) {
		updateRows(share => ({ ...share, processing_job: jobs[share.id] ?? null }));
		if (changed) void refreshPapers(shareStart, true);
	}
	async function retryShare(share: LibraryGroupShare, jobId: string) {
		if (retryingShare) return;
		retryingShare = share.id;
		try {
			await retryGroupShareGuide(localStorage.token, share.id, jobId);
			await refreshPapers(shareStart, true);
			activity?.refreshNow();
		} catch (reason) { toast.error($i18n.t(message(reason))); }
		finally { retryingShare = ''; }
	}
	let shareRequest = 0;
	let loadRequest = 0;
	let readVersion = 0;
	let allReadVersion = 0;
	const paperReadVersions = new Map<string, number>();
	const sortFields = [['name', 'Name'], ['identity', 'Identity'], ['shares', 'Shared paper count'], ['topics', 'Top topics'], ['last', 'Last share']] as const;
	type MemberSort = typeof sortFields[number][0];
	let memberSort: MemberSort = 'identity', memberDescending = false;
	let showAlumni = false;
	function sortMembers(field: MemberSort) {
		memberDescending = memberSort === field ? !memberDescending : field === 'shares' || field === 'last';
		memberSort = field;
	}
	let memberPeriod: import('$lib/apis/library').WeekPeriod = '1w';
	let memberStart = '', memberEnd = '', rosterRequest = 0;
	const rank = (member: LibraryGroupMember) => {
		const i = memberIdentities.indexOf(member.profile.identity as typeof memberIdentities[number]);
		return i < 0 ? memberIdentities.length : i;
	};
	$: sortedMembers = members.filter(member => showAlumni || member.profile.status !== 'alumni').sort((a, b) => {
		const order = memberSort === 'shares' ? a.contributions.shares - b.contributions.shares
			: memberSort === 'last' ? (a.contributions.last_shared_at ?? 0) - (b.contributions.last_shared_at ?? 0)
			: memberSort === 'topics' ? (a.contributions.topics[0]?.name ?? '').localeCompare(b.contributions.topics[0]?.name ?? '', $i18n.language)
			: memberSort === 'identity' ? rank(a) - rank(b) : a.name.localeCompare(b.name, $i18n.language);
		return (memberDescending ? -order : order) || a.name.localeCompare(b.name, $i18n.language);
	});
	$: memberWindow = memberPeriod === 'custom_weeks' ? [memberPeriod, memberStart, memberEnd].join(':') : memberPeriod;
	$: managerCount = members.filter((item) => item.role === 'manager').length;
	// With a main manager the group always keeps a manager; older groups keep their last one.
	$: hasMain = members.some((item) => item.main);
	$: pendingJoins = joinRequests.filter((item) => item.status === 'pending');
	$: if (shareView === 'list') restoreShareList();
	$: timelineDays = Object.entries(shareDayCounts)
		.sort(([a], [b]) => shareSort === 'oldest' ? a.localeCompare(b) : b.localeCompare(a))
		.map(([day, count]) => ({ day, count }));
	const tabs = [['papers', 'Papers'], ['overview', 'Overview'], ['members', 'Members'], ['terms', 'Terms'], ['requests', 'Share requests']] as const;
	$: if (group?.id === groupId) void openTab(tab, groupId, tab === 'members' ? memberWindow : '');
	$: manager = group?.role === 'manager';
	$: void load(groupId);
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));
	const compactSelector = '!h-7 !rounded-lg !px-2.5 !py-0 [&>*]:!text-xs';
	const compactMenu = 'min-w-44 [&_[role=option]]:py-1.5 [&_[role=option]]:text-xs [&_input]:text-xs';
	// Keep the active filter listed even when the latest facets no longer include it.
	$: authorItems = [{ value: '', label: $i18n.t('All authors') },
		...(author && !authorOptions.some((item) => item.name === author) ? [{ value: author, label: author }] : []),
		...authorOptions.map((item) => ({ value: item.name, label: item.name }))];
	$: sharerItems = sharerOptions.map((item) => ({ value: item.user_id, label: item.name }));
	// One menu for the collection and, within group papers, the group's role, so no control appears or disappears.
	$: collectionItems = [{ value: '', label: $i18n.t('All') }, { value: 'shared', label: $i18n.t('Shared papers') }, { value: 'output', label: $i18n.t('Group papers') },
		...(['led', 'participated'] as const).map((value) => ({ value: `output:${value}`, label: `${$i18n.t('Group papers')} · ${$i18n.t(outputRoleLabels[value])}` }))];
	const scopeOf = (value: string) => value.split(':') as ['' | 'shared' | 'output', (LibraryOutputRole | '')?];
	$: graphScope = graphShare ? { group_id: groupId, collection: 'all' as const } : {
		group_id: groupId, tags: graphTags, ...(graphQuery ? { query: graphQuery } : {}), ...(graphDays ? { days: graphDays } : {}),
		...(graphAuthor ? { author: graphAuthor } : {}), ...(graphSharers.length ? { sharer: graphSharers } : {}),
		...(graphArticleType ? { article_type: graphArticleType } : {}),
		collection: graphCollection, ...(graphCollection !== 'shared' && graphRole ? { role: graphRole } : {})
	};

	function analyzeSelection(selection: { entities: string[]; paperIds: string[]; community?: number; label: string }) {
		showGraph = false; tab = 'overview';
		openAnalysis(groupId, {
			collection: graphCollection, role: graphCollection !== 'shared' && graphRole ? graphRole : null, tags: graphTags,
			members: graphSharers, authors: graphAuthor ? [graphAuthor] : [], entities: selection.entities,
			community: selection.community != null ? { id: selection.community, label: selection.label } : null
		});
	}

	async function load(id: string) {
		const request = ++loadRequest;
		++shareRequest;
		busy = true; group = null; loadedTab = ''; members = []; shares = [];
		++requestsLoad; shareRequests = []; requestsBusy = false; requestsError = ''; requestDecision = '';
		joinRequests = []; joinDecision = ''; replies = {};
		shareDayCounts = {}; shareTotal = 0; shareOffset = 0; shareStart = 0; sharesBusy = false; sharesRefreshing = false;
		searchController?.abort(); browsingPage = undefined; displayedScope = '';
		query = ''; appliedQuery = ''; selectedTags = []; days = null; shareSort = 'newest';
		author = ''; sharers = []; collection = ''; role = ''; authorOptions = []; articleType = ''; articleTypes = [];
		const scope = searchScope(), initialList = shareRequest, readAtRequest = readVersion;
		try {
			const [detail, shareList] = await Promise.all([getResearchGroup(localStorage.token, id), listGroupShares(localStorage.token, id)]);
			if (request !== loadRequest || id !== groupId) return;
			group = detail;
			if (initialList === shareRequest) showPage(shareList, 0, false, scope, '', readAtRequest);
			glossaries = detail.settings?.glossaries ?? [];
		} catch (reason) { if (request === loadRequest) toast.error(message(reason)); }
		finally { if (request === loadRequest) busy = false; }
	}
	function searchScope() {
		return JSON.stringify([groupId, selectedTags, days, author, sharers, collection, role, shareSort, articleType]);
	}
	function updateRows(update: (share: LibraryGroupShare) => LibraryGroupShare) {
		const visible = shares;
		shares = visible.map(update);
		if (browsingPage) {
			const page = browsingPage.page;
			browsingPage = {...browsingPage, page: {...page, items: page.items === visible ? shares : page.items.map(update)}};
		}
	}
	export function markPaperNotificationsRead(shareId?: string) {
		const version = ++readVersion;
		if (shareId) paperReadVersions.set(shareId, version);
		else { allReadVersion = version; paperReadVersions.clear(); }
		updateRows((share) => (!shareId || share.id === shareId) && share.is_new ? { ...share, is_new: false } : share);
	}
	function showPage(result: SharePage, offset: number, append: boolean, scope: string, keyword: string, readAtRequest = readVersion) {
		const items = readAtRequest === readVersion ? result.items : result.items.map((share) =>
			share.is_new && (allReadVersion > readAtRequest || (paperReadVersions.get(share.id) ?? 0) > readAtRequest)
				? { ...share, is_new: false } : share);
		if (append) {
			const loaded = new Set(shares.map(share => share.id));
			shares = [...shares, ...items.filter(share => !loaded.has(share.id))];
		} else {
			shares = items; shareStart = offset;
		}
		articleTypes = result.article_types ?? []; tagOptions = result.tags ?? []; authorOptions = result.authors ?? []; sharerOptions = result.sharers ?? [];
		shareDayCounts = result.day_counts ?? {}; shareTotal = result.total ?? shares.length;
		shareOffset = shareStart + shares.length;
		displayedScope = scope;
		if (!keyword && !shareStart) browsingPage = {scope, page: {...result, items: shares}};
	}
	function submitSearch(value: string) {
		const scope = searchScope();
		if (value === appliedQuery && (sharesBusy || displayedScope === scope)) return;
		appliedQuery = value;
		if (!value && browsingPage?.scope === scope) {
			++shareRequest;
			searchController?.abort();
			sharesBusy = false; sharesRefreshing = false;
			showPage(browsingPage.page, 0, false, scope, '');
		} else {
			void searchShares();
		}
	}
	async function searchShares(append = false, seekOffset = 0, quiet = false) {
		if ((append || quiet) && sharesBusy) return;
		const request = ++shareRequest, id = groupId;
		const offset = append ? shareOffset : seekOffset;
		const scope = searchScope(), keyword = appliedQuery, readAtRequest = readVersion;
		searchController?.abort();
		const controller = new AbortController();
		searchController = controller;
		sharesBusy = true; sharesRefreshing = !append && !quiet;
		try {
			const fetchWindow = (offset: number) => listGroupShares(localStorage.token, id, keyword, controller.signal, {
				tags: selectedTags, days, ...(articleType ? { article_type: articleType } : {}), ...(author ? { author } : {}), ...(sharers.length ? { sharer: sharers } : {}), ...(collection ? { collection } : {}), ...(collection === 'output' && role ? { role } : {}), sort: shareSort, ...(offset ? { offset } : {})
			});
			const result = await fetchWindow(offset);
			const target = quiet ? Math.min(shares.length, result.total - offset) : 0;
			while (result.items.length && result.items.length < target && request === shareRequest) {
				const page = await fetchWindow(offset + result.items.length);
				if (!page.items.length) break;
				result.items.push(...page.items);
			}
			if (request !== shareRequest || id !== groupId || (seekOffset && shareView !== 'timeline')) return;
			showPage(result, offset, append, scope, keyword, readAtRequest);
		} catch (reason) { if (!controller.signal.aborted && request === shareRequest) { displayedScope = ''; toast.error(message(reason)); } }
		finally { if (request === shareRequest) { sharesBusy = false; sharesRefreshing = false; } }
	}
	async function seekShareDay(day: string, offset: number) {
		const index = offset - shareStart;
		if (index < 0 || shares[index]?.shared_day !== day) await searchShares(false, offset);
	}
	function restoreShareList() {
		if (shareStart) void searchShares();
	}
	function filterDays(value: number | null) { days = value; void searchShares(); }
	async function openTab(value: typeof tab, id: string, periodKey: string) {
		const key = `${id}:${value}:${periodKey}`;
		if (loadedTab === key) return;
		const periodChanged = loadedTab.startsWith(`${id}:members:`);
		loadedTab = key;
		try {
			if (value === 'requests') await loadShareRequests(id);
			else if (value === 'members') await loadMembers(id, !periodChanged);
		} catch (reason) { if (id === groupId) { loadedTab = ''; toast.error(message(reason)); } }
	}
	async function loadMembers(id: string, withJoins = true) {
		const request = ++rosterRequest;
		if (memberPeriod === 'custom_weeks' && !(memberStart && memberEnd && memberStart <= memberEnd)) { members = []; return; }
		const [result, joins] = await Promise.all([listGroupMembers(localStorage.token, id, memberPeriod, {start: memberStart, end: memberEnd}),
			withJoins && group?.role === 'manager' ? listJoinRequests(localStorage.token, id) : null]);
		if (id !== groupId) return;
		if (request === rosterRequest) members = result.items;
		if (joins) joinRequests = joins.items;
	}
	async function decideJoin(item: LibraryJoinRequest, approve: boolean) {
		if (joinDecision) return;
		const id = groupId;
		joinDecision = item.id;
		try {
			const saved = await decideJoinRequest(localStorage.token, id, item.id, approve);
			if (id !== groupId) return;
			joinRequests = [...joinRequests.filter((entry) => entry.id !== saved.id && entry.status === 'pending'), saved,
				...joinRequests.filter((entry) => entry.id !== saved.id && entry.status !== 'pending')];
			if (group) group = { ...group, pending_joins: joinRequests.filter((entry) => entry.status === 'pending').length };
			if (saved.status === 'approved') await loadMembers(id);
			onChanged();
		} catch (reason) { toast.error(message(reason)); }
		finally { if (id === groupId) joinDecision = ''; }
	}
	function showLog() {
		requestsView = 'log';
		if (!members.length) loadMembers(groupId).catch((reason) => toast.error(message(reason)));
	}
	export function filter(next: { tags?: string[]; sharers?: string[] }) {
		if (next.tags) selectedTags = next.tags;
		if (next.sharers) sharers = next.sharers;
		tab = 'papers';
		void searchShares();
	}
	function filterTag(value: string) { selectedTags = selectedTags.includes(value) ? selectedTags.filter(tag => tag !== value) : [...selectedTags, value]; void searchShares(); }
	function toggleShareSort() { shareSort = shareSort === 'newest' ? 'oldest' : 'newest'; void searchShares(); }
	function shareActions(manager: boolean, inLibrary = false) {
		const notice = manager ? undefined : 'Requires approval from the group PI';
		return [...(inLibrary ? [] : [{ id: 'save', label: 'Add to my bookshelf', icon: LibraryIcon }]),
			{ id: 'graph', label: 'Graph', icon: GraphIcon }, { id: 'discussion', label: 'Discussion', icon: ChatBubbles },
			{ id: 'supplements', label: 'Supplementary materials', icon: Clip },
			{ id: 'history', label: 'History', icon: HistoryIcon },
			{ id: 'edit', label: 'Edit details', icon: Pencil, notice },
			{ id: 'version', label: 'Update version', icon: ArrowPath, notice },
			...(manager ? [{ id: 'delete', label: 'Remove from group', icon: Trash }] : [])];
	}
	const shanghaiInputValue = (epoch: number) => new Date((epoch + 8 * 3600) * 1000).toISOString().slice(0, 19);
	function shareAction(share: LibraryGroupShare, action: string) {
		if (action === 'save') { savingShare = share; showSave = true; }
		else if (action === 'graph') openGraph(share);
		else if (action === 'discussion') void open(share, action);
		else if (action === 'history') { historyShare = share; showHistory = true; }
		else if (action === 'supplements') { supplementsShare = share; showSupplements = true; }
		else if (action === 'version') void chooseVersion(share);
		else if (action === 'delete' && manager) { removing = share; confirmRemove = true; }
		else if (action === 'edit') {
			editingShare = share;
			editTags = [...share.tags];
			editNote = share.note;
			editShareTime = shanghaiInputValue(share.created_at);
			editAuthors = share.collection === 'output' ? authorMarks(share.bib) : [];
			editMembers = (share.member_authors ?? []).map((item) => item.index);
			editRole = share.role ?? '';
			editPublished = share.published ?? '';
			showEdit = true;
		}
	}
	async function saveShare() {
		if (!editingShare || saving) return;
		saving = true;
		try {
			const changes: LibraryShareChanges & LibraryOutputChanges = {};
			if (JSON.stringify(editTags) !== JSON.stringify(editingShare.tags)) changes.tags = editTags;
			if (editNote.trim() !== editingShare.note) changes.note = editNote.trim();
			const output = editingShare.collection === 'output';
			if (output) outputChanges(editingShare, changes);
			else {
				const timestamp = Date.parse(`${editShareTime}+08:00`) / 1000;
				const input = editShareTime.length === 16 ? `${editShareTime}:00` : editShareTime;
				if (!Number.isInteger(timestamp) || timestamp <= 0 || timestamp > Date.now() / 1000 || shanghaiInputValue(timestamp) !== input)
					throw new Error('Enter a valid share time');
				if (timestamp !== editingShare.created_at) changes.created_at = timestamp;
			}
			if (!Object.keys(changes).length) { showEdit = false; return; }
			if (manager) {
				await updateGroupShare(localStorage.token, editingShare.id, changes);
				await refreshPapers(changes.created_at !== undefined || changes.published !== undefined ? 0 : shareStart);
				if (changes.created_at) onChanged();
			} else {
				await submitShareRequest(localStorage.token, editingShare.id, { kind: 'metadata', changes });
				toast.success($i18n.t('Share request submitted'));
				loadedTab = '';
			}
			showEdit = false;
		}
		catch (reason) { toast.error(message(reason)); }
		finally { saving = false; }
	}
	function outputChanges(share: LibraryGroupShare, changes: LibraryShareChanges & LibraryOutputChanges) {
		if (editPublished !== (share.published ?? '')) changes.published = editPublished || null;
		if (editAuthors.length && editMembers.join() !== (share.member_authors ?? []).map((item) => item.index).join()) {
			if (!editMembers.length) throw new Error('Choose which authors are group members');
			changes.member_authors = editMembers;
		}
		if (!editAuthors.length && editRole && editRole !== share.role) changes.role = editRole;
		return changes;
	}
	async function open(share: Pick<LibraryGroupShare, 'id'>, panel = '', supplement?: { id: string; page?: number }) {
		if (panel === 'info') {
			if (active) { infoShareId = share.id; showInfo = true; }
			return;
		}
		if (opening) return;
		opening = share.id;
		try {
			const paperId = (await openGroupShare(localStorage.token, share.id)).id;
			markPaperNotificationsRead(share.id);
			onPaperOpened(share.id);
			const params = new URLSearchParams({ group: groupId, share: share.id, ...(panel ? { panel } : {}) });
			if (supplement) {
				params.set('supplement', supplement.id);
				if (supplement.page !== undefined) params.set('supplementPage', String(supplement.page));
			}
			await goto(`/library/papers/${encodeURIComponent(paperId)}?${params}`);
		} catch (reason) { toast.error(message(reason)); }
		finally { opening = ''; }
	}
	function openGraph(share: LibraryGroupShare | null = null) {
		graphShare = share; graphTags = [...selectedTags]; graphAuthor = author; graphSharers = [...sharers];
		graphQuery = appliedQuery; graphDays = days; graphArticleType = articleType; showGraph = true;
		graphCollection = collection || 'all'; graphRole = role;
	}
	function countSupplements(id: string, items: LibrarySupplement[]) {
		const kinds = [...new Set(items.map((item) => item.kind))].sort();
		updateRows(share => share.id === id ? { ...share, supplement_count: items.length, supplement_kinds: kinds, supplement_summary: summarize(items) } : share);
	}
	function markSaved(id: string | undefined) {
		updateRows(share => share.id === id ? { ...share, in_library: true } : share);
	}
	async function removeShare() {
		if (!removing || !manager) return;
		try {
			await revokeGroupShare(localStorage.token, removing.id);
			await refreshPapers(shareOffset >= shareTotal && shares.length <= 1 ? 0 : shareStart);
			onChanged();
		}
		catch (reason) { toast.error(message(reason)); }
		finally { removing = null; }
	}
	async function chooseVersion(share: LibraryGroupShare) {
		updating = share; versionPaperId = ''; selectedVersionPaper = undefined;
		versionQuery = ''; ownPapers = []; versionPage = 0; versionHasMore = false; showVersion = true;
		await loadVersionPapers();
	}
	async function loadVersionPapers(append = false) {
		if (!updating || (append && versionBusy)) return;
		const query = versionQuery.trim();
		const page = append && query === versionLoadedQuery ? versionPage + 1 : 1;
		versionSearch?.abort();
		const controller = new AbortController();
		versionSearch = controller;
		versionBusy = true;
		try {
			const result = await listPapers(localStorage.token, query, page, controller.signal);
			if (controller.signal.aborted || !showVersion) return;
			const options = result.items.filter(item => item.id !== updating?.library_paper_id)
				.map(item => ({ value: item.id, label: item.title }));
			const existing = new Set(page === 1 ? [] : ownPapers.map(item => item.value));
			ownPapers = page === 1 ? options : [...ownPapers, ...options.filter(item => !existing.has(item.value))];
			versionLoadedQuery = query;
			versionPage = page;
			versionHasMore = page * (result.page_size || 30) < result.total;
		} catch (reason) { if (!controller.signal.aborted) toast.error(message(reason)); }
		finally { if (versionSearch === controller) versionBusy = false; }
	}
	async function updateVersion() {
		if (!updating || !versionPaperId || saving) return;
		saving = true;
		try {
			if (manager) {
				const saved = await updateShareVersion(localStorage.token, updating.id, versionPaperId);
				updateRows(item => item.id === saved.id ? saved : item);
				onChanged();
				toast.success($i18n.t('Members will read the new version next time they open it'));
			} else {
				await submitShareRequest(localStorage.token, updating.id, { kind: 'version', paper_id: versionPaperId });
				toast.success($i18n.t('Share request submitted'));
				loadedTab = '';
			}
			showVersion = false;
		} catch (reason) { toast.error(message(reason)); }
		finally { saving = false; }
	}
	async function loadShareRequests(id = groupId) {
		const generation = ++requestsLoad;
		requestsBusy = true;
		requestsError = '';
		try {
			const result = await listShareRequests(localStorage.token, id);
			if (generation === requestsLoad && id === groupId) shareRequests = result.items;
		} catch (reason) {
			if (generation === requestsLoad && id === groupId) requestsError = message(reason);
		} finally {
			if (generation === requestsLoad) requestsBusy = false;
		}
	}
	async function reviewShareRequest(proposal: LibraryShareRequest, decision: LibraryRequestDecision) {
		if (!manager || requestDecision || proposal.status !== 'pending') return;
		const id = groupId;
		requestDecision = proposal.id;
		try {
			const result = await decideShareRequest(localStorage.token, id, proposal.id, decision, replies[proposal.id] ?? '');
			if (id !== groupId) return;
			shareRequests = shareRequests.map(item => item.id === result.id ? result : item);
			replies[proposal.id] = '';
			if (result.status === 'approved') await refreshPapers();
			onChanged();
		} catch (reason) { toast.error(message(reason)); }
		finally { if (id === groupId) requestDecision = ''; }
	}
	async function setRole(member: LibraryGroupMember, role: 'manager' | 'member') {
		try {
			const saved = await updateGroupMemberRole(localStorage.token, groupId, member.user_id, role);
			members = members.map((item) => item.user_id === saved.user_id ? { ...saved, contributions: item.contributions } : item);
			if (member.user_id === currentUserId) { tab = 'members'; await load(groupId); onChanged(); }
		} catch (reason) { toast.error(message(reason)); }
	}
	function findCandidates() {
		if (candidateTimer) clearTimeout(candidateTimer);
		candidateTimer = setTimeout(async () => {
			candidateRequest?.abort(); const request = new AbortController(); candidateRequest = request;
			try { candidates = candidateQuery.trim().length < 2 ? [] : (await searchGroupCandidates(localStorage.token, groupId, candidateQuery, request.signal)).items; }
			catch (reason) { if (!request.signal.aborted) toast.error(message(reason)); }
		}, 250);
	}
	async function addMember(userId: string) {
		try {
			await addGroupMembers(localStorage.token, groupId, [userId]);
			await loadMembers(groupId, false);
			candidates = candidates.filter((item) => item.user_id !== userId); onChanged();
			editMember(members.find((item) => item.user_id === userId) ?? null);
		} catch (reason) { toast.error(message(reason)); }
	}
	function editMember(member: LibraryGroupMember | null) {
		if (!member) return;
		editing = member; profile = { identity: member.profile.identity ?? '', note: member.profile.note ?? '', status: member.profile.status ?? 'active' }; showAdd = false; showProfile = true;
	}
	// Identity is one of a few categories, so managers pick it right in the roster. Names stay as written.
	$: identityItems = memberIdentities.map((value) => ({ value, label: value }));
	async function setIdentity(member: LibraryGroupMember, identity: string) {
		if (identity === (member.profile.identity ?? '')) return;
		try {
			const saved = await updateGroupMember(localStorage.token, groupId, member.user_id, { identity });
			members = members.map((item) => item.user_id === saved.user_id ? { ...saved, contributions: item.contributions } : item);
		} catch (reason) { toast.error(message(reason)); }
	}
	async function saveProfile() {
		if (!editing || saving) return;
		saving = true;
		try {
			const saved = await updateGroupMember(localStorage.token, groupId, editing.user_id, profile);
			members = members.map((item) => item.user_id === saved.user_id ? { ...saved, contributions: item.contributions } : item); showProfile = false;
		} catch (reason) { toast.error(message(reason)); }
		finally { saving = false; }
	}
	async function removeMember() {
		if (!removingMember) return;
		try { await removeGroupMember(localStorage.token, groupId, removingMember.user_id); members = members.filter((item) => item.user_id !== removingMember?.user_id); onChanged(); }
		catch (reason) { toast.error(message(reason)); }
		finally { removingMember = null; }
	}
	onDestroy(() => { ++shareRequest; ++loadRequest; searchController?.abort(); if (candidateTimer) clearTimeout(candidateTimer); candidateRequest?.abort(); versionSearch?.abort(); });
</script>

{#if active && tab === 'papers'}<LibraryActivity bind:this={activity} {groupId} update={updateActivity} />{/if}

{#snippet approvalDiff(before: string, after: string)}
	<dl class="grid gap-2 sm:grid-cols-2">
		<div class="min-w-0 rounded-lg bg-gray-50 p-2 dark:bg-gray-850">
			<dt class="text-xs text-gray-500">{$i18n.t('Before')}</dt>
			<dd class="mt-1 whitespace-pre-wrap break-words">{before}</dd>
		</div>
		<div class="min-w-0 rounded-lg bg-gray-50 p-2 dark:bg-gray-850">
			<dt class="text-xs text-gray-500">{$i18n.t('Proposed change')}</dt>
			<dd class="mt-1 whitespace-pre-wrap break-words">{after}</dd>
		</div>
	</dl>
{/snippet}

{#snippet requestTrail(item: { status: string; decided_by_name?: string; decided_at?: number; replies?: LibraryRequestReply[] })}
	{#if decidedBy[item.status] && item.decided_by_name}<p class="text-xs text-gray-500">{$i18n.t(decidedBy[item.status], { name: item.decided_by_name })}{#if item.decided_at} · {dayjs(item.decided_at * 1000).format('YYYY-MM-DD HH:mm')}{/if}</p>{/if}
	{#each item.replies ?? [] as reply}<p class="whitespace-pre-wrap break-words rounded-lg bg-gray-50 px-2.5 py-1.5 text-xs dark:bg-gray-850"><span class="text-gray-500">{reply.by_name} · {dayjs(reply.at * 1000).format('MM-DD HH:mm')}</span><br />{reply.text}</p>{/each}
{/snippet}

{#snippet decisionControls(id: string, busy: boolean, onDecide: (decision: LibraryRequestDecision) => void)}
	<div class="space-y-2">
		<textarea bind:value={replies[id]} maxlength="1000" rows="2" aria-label={$i18n.t('Reply (optional)')} placeholder={$i18n.t('Reply (optional)')} class="w-full resize-y rounded-lg bg-gray-50 px-2.5 py-1.5 text-xs outline-none dark:bg-gray-850"></textarea>
		<div class="flex justify-end gap-1">
			<Tooltip content={$i18n.t('Reply without a decision. The request stays pending.')}><button type="button" class="rounded-lg px-2.5 py-1 text-xs hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850" disabled={busy || !replies[id]?.trim()} on:click={() => onDecide('other')}>{$i18n.t('Other')}</button></Tooltip>
			<button type="button" class="rounded-lg px-2.5 py-1 text-xs hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850" disabled={busy} on:click={() => onDecide('reject')}>{$i18n.t('Reject')}</button>
			<button type="button" class="inline-flex items-center gap-1 rounded-lg bg-gray-900 px-2.5 py-1 text-xs text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={busy} on:click={() => onDecide('approve')}>{$i18n.t('Approve')}</button>
		</div>
	</div>
{/snippet}

<LibraryPaperInfoDialog bind:show={showInfo} shareId={infoShareId} onShareSaved={() => { void refreshPapers(); onChanged(); }} />
<ConfirmDialog bind:show={confirmRemove} title={$i18n.t('Remove from group')} message={$i18n.t('Remove "{{title}}" from the group? Its discussion is kept in the records.', { title: removing?.title ?? '' })} confirmLabel={$i18n.t('Remove')} onConfirm={removeShare} />
<ConfirmDialog bind:show={confirmRemoveMember} title={$i18n.t('Remove member')} message={$i18n.t('Remove {{name}} from this research group? Papers in their own library are kept.', { name: removingMember?.name ?? '' })} confirmLabel={$i18n.t('Remove')} onConfirm={removeMember} />
<Modal bind:show={showGraph} size="xl"><div class="flex h-[min(86dvh,820px)] flex-col">
	<div class="flex shrink-0 items-center justify-between border-b border-gray-100 px-4 py-3 dark:border-gray-850"><h2 class="text-sm font-medium">{$i18n.t('Graph')}</h2><button class="rounded-lg p-1" aria-label={$i18n.t('Close')} on:click={() => showGraph = false}><X className="size-4" /></button></div>
	<div class="flex shrink-0 flex-wrap items-center gap-2 px-4 pt-3 text-xs text-gray-500">
		<span class="inline-flex items-center gap-1.5"><UserGroup className="size-3.5" />{group?.name ?? ''}</span>
		{#if graphShare}
			<span class="min-w-0 truncate" title={graphShare.title}>· {graphShare.title}</span>
		{:else}
			<LibraryTagFilter tags={tagOptions} selected={graphTags} label="Group tags" className="w-32" onChange={(next) => graphTags = next} />
			<div class="w-32"><Selector bind:value={graphAuthor} items={authorItems} triggerClassName={compactSelector} contentClassName={compactMenu} ariaLabel={$i18n.t('Author')} placeholder={$i18n.t('All authors')} searchPlaceholder={$i18n.t('Search')} /></div>
			{@render memberFilter(graphSharers, (next) => graphSharers = next)}
			<div class="w-36"><Selector value={graphCollection === 'all' ? '' : graphCollection === 'output' && graphRole ? `output:${graphRole}` : graphCollection} items={collectionItems} triggerClassName={compactSelector} contentClassName={compactMenu} searchEnabled={false} onSelect={(value) => { const [next, nextRole = ''] = scopeOf(value); graphCollection = next || 'all'; graphRole = nextRole; }} ariaLabel={$i18n.t('Group papers')} placeholder={$i18n.t('All')} /></div>
			{#if graphDays}<span>{$i18n.t('Last {{count}} days', { count: graphDays })}</span>{/if}
			{#if graphQuery}<span class="truncate">{graphQuery}</span>{/if}
		{/if}
	</div>
	<div class="flex min-h-0 flex-1 flex-col overflow-y-auto">{#if showGraph}<LibraryGraph paperIds={graphShare ? [graphShare.id] : []} scope={graphScope} originGroup={groupId} allow3d onAnalyze={analyzeSelection} />{/if}</div>
</div></Modal>
<Modal bind:show={showHistory} size="md">
	<div class="flex h-[min(70dvh,640px)] flex-col p-5 text-sm">
		<div class="flex shrink-0 items-start justify-between gap-3">
			<div class="min-w-0"><h2 class="text-base font-medium">{$i18n.t('History')}</h2><p class="truncate text-xs text-gray-500" title={historyShare?.title}>{historyShare?.title ?? ''}</p></div>
			<button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => showHistory = false}><X className="size-4" /></button>
		</div>
		<div class="mt-2 min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]">{#if showHistory && historyShare}<LibraryGroupLog {groupId} shareId={historyShare.id} />{/if}</div>
	</div>
</Modal>
{#if supplementsShare}
	{@const id = supplementsShare.id}
	<LibrarySupplementDialog bind:show={showSupplements} owner={{shareId: id}} title={supplementsShare.title}
		summary={shares.find(share => share.id === id)?.supplement_summary} onChange={(items) => countSupplements(id, items)} />
{/if}
<Modal bind:show={showSave} size="sm">{#if showSave && savingShare}<LibrarySaveShareDialog shareId={savingShare.id} title={savingShare.title} onClose={() => showSave = false} onSaved={() => markSaved(savingShare?.id)} />{/if}</Modal>
{#if showShare}<LibraryShareDialog bind:show={showShare} groups={groups.filter((item) => item.can_share !== false)} {groupId} onClose={() => showShare = false} onShared={() => { void refreshPapers(0).then(() => activity?.refreshNow()); onChanged(); }} />{/if}
<Modal bind:show={showEdit} size="sm">
	<form class="space-y-4 p-5 text-sm" on:submit|preventDefault={saveShare}>
		<div class="flex items-center justify-between gap-3"><h2 class="text-base font-medium">{$i18n.t('Edit details')}</h2><button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => showEdit = false}><X className="size-4" /></button></div>
		<div class="space-y-2"><span class="text-xs text-gray-500">{$i18n.t('Tags')}</span>
			<LibraryTagEditor values={editTags} options={tagOptions} disabled={saving} onChange={next => editTags = next} />
		</div>
		<label class="block space-y-2"><span class="text-xs text-gray-500">{$i18n.t('Summary')}</span><textarea bind:value={editNote} maxlength="4000" class="min-h-28 w-full resize-y rounded-xl bg-gray-50 p-3 outline-none dark:bg-gray-850"></textarea></label>
		{#if editingShare?.collection === 'output'}
			<LibraryOutputFields authors={editAuthors} bind:checked={editMembers} bind:role={editRole} bind:published={editPublished} />
		{:else}
			<label class="block space-y-2">
				<span class="text-xs text-gray-500">{$i18n.t('Share time (Beijing time)')}</span>
				<input type="datetime-local" step="1" max={shanghaiInputValue(Math.floor(Date.now() / 1000))} required bind:value={editShareTime}
					class="w-full rounded-xl bg-gray-50 px-3 py-2 outline-none dark:bg-gray-850" />
			</label>
		{/if}
		<div class="flex justify-end gap-2"><button type="button" class="rounded-lg px-3 py-2 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => showEdit = false}>{$i18n.t('Cancel')}</button><button type="submit" disabled={saving} class="rounded-lg bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900">{$i18n.t(manager ? 'Save' : 'Submit request')}</button></div>
	</form>
</Modal>
<Modal bind:show={showVersion} size="sm">
	<form class="space-y-4 p-5 text-sm" on:submit|preventDefault={updateVersion}>
		<div class="flex items-center justify-between gap-3"><h2 class="text-base font-medium">{$i18n.t('Update version')}</h2><button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => showVersion = false}><X className="size-4" /></button></div>
		<p class="truncate text-gray-500" title={updating?.title}>{updating?.title ?? ''}</p>
		<div class="space-y-2">
			<div class="flex items-center gap-2 rounded-xl bg-gray-50 px-3 dark:bg-gray-850">
				<Search className="size-4 shrink-0 text-gray-400" />
				<input type="search" bind:value={versionQuery} on:input={() => loadVersionPapers()} on:keydown={(event) => { if (event.key === 'Enter') { event.preventDefault(); void loadVersionPapers(); } }}
					class="min-w-0 flex-1 bg-transparent py-2 outline-none" aria-label={$i18n.t('Search papers')} placeholder={$i18n.t('Search papers')} />
				{#if versionBusy}<Spinner className="size-3.5" />{/if}
			</div>
			<Selector bind:value={versionPaperId} items={versionOptions} searchEnabled={false}
				onSelect={(id) => selectedVersionPaper = versionOptions.find(item => item.value === id)}
				ariaLabel={$i18n.t('New version from my library')} placeholder={$i18n.t('Choose a paper')} />
			{#if versionHasMore}<button type="button" class="rounded-lg px-2 py-1 text-xs hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" disabled={versionBusy} on:click={() => loadVersionPapers(true)}>{$i18n.t('Load More')}</button>{/if}
		</div>
		<p class="text-xs text-gray-400">{$i18n.t('The discussion stays. Members read the new version next time they open it; their notes stay private.')}</p>
		<div class="flex justify-end gap-2"><button type="button" class="rounded-lg px-3 py-2 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => showVersion = false}>{$i18n.t('Cancel')}</button><button type="submit" class="flex items-center gap-2 rounded-lg bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={saving || !versionPaperId}>{#if saving}<Spinner className="size-3.5" />{/if}{$i18n.t(manager ? 'Update' : 'Submit request')}</button></div>
	</form>
</Modal>
<Modal bind:show={showProfile} size="sm">
	<form class="space-y-4 p-5 text-sm" on:submit|preventDefault={saveProfile}>
		<div class="flex items-center justify-between gap-3"><div class="flex min-w-0 items-center gap-2">{#if editing?.user_id}<ProfileImage userId={editing.user_id} className="size-6 shrink-0" />{/if}<h2 class="truncate text-base font-medium">{editing?.name}</h2></div><button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => showProfile = false}><X className="size-4" /></button></div>
		<div class="space-y-3">
			<div class="space-y-2"><span class="text-xs text-gray-500">{$i18n.t('Identity')}</span><Selector bind:value={profile.identity} searchEnabled={false} placeholder={$i18n.t('Choose')} items={[{ value: '', label: '–' }, ...identityItems]} ariaLabel={$i18n.t('Identity')} /></div>
			<div class="flex items-center gap-2"><Checkbox state={profile.status === 'alumni' ? 'checked' : 'unchecked'} ariaLabel={$i18n.t('Alumni')} on:change={(event) => profile.status = event.detail === 'checked' ? 'alumni' : 'active'} /><span>{$i18n.t('Alumni')}</span></div>
		</div>
		<label class="block space-y-2"><span class="text-xs text-gray-500">{$i18n.t('Manager note')}</span><textarea bind:value={profile.note} maxlength="2000" class="min-h-20 w-full resize-y rounded-xl bg-gray-50 p-3 outline-none dark:bg-gray-850"></textarea><span class="text-xs text-gray-400">{$i18n.t('Visible only to group managers')}</span></label>
		<div class="flex justify-end gap-2"><button type="button" class="rounded-lg px-3 py-2 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => showProfile = false}>{$i18n.t('Cancel')}</button><button type="submit" class="flex items-center gap-2 rounded-lg bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={saving}>{#if saving}<Spinner className="size-3.5" />{/if}{$i18n.t('Save')}</button></div>
	</form>
</Modal>

{#snippet memberFilter(selected: string[], onChange: (next: string[]) => void)}
	<MultiSelect value={selected} controlled={true} options={[...sharerItems, ...selected.filter((id) => !sharerItems.some((item) => item.value === id)).map((id) => ({ value: id, label: shares.find((item) => item.user_id === id)?.sharer_name || id }))]}
		searchEnabled={sharerItems.length > 8} clearable={true} ariaLabel={$i18n.t('Sharer')} placeholder={$i18n.t('All members')} searchPlaceholder={$i18n.t('Search')}
		summary={selected.length ? `${$i18n.t('Sharer')} · ${selected.length}` : ''} contentClassName="[&_button]:text-xs [&_input]:text-xs"
		className="h-7 w-28 min-w-0 rounded-lg bg-gray-50 px-2.5 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800"
		on:change={(event) => onChange(event.detail)} />
{/snippet}

{#snippet heading()}
	{@const about = [group?.section, group?.description].filter(Boolean).join(' · ')}
	<LibraryWorkspaceHeading title={group?.name ?? ''} titleTooltip={group?.name} subtitle={about || $i18n.t('Research group')}
		subtitleTooltip={about || undefined} group>
		<UserGroup slot="icon" className="size-[18px]" />
		<svelte:fragment slot="badge">{#if manager}<Badge type="info" content={$i18n.t('Manager')} />{/if}</svelte:fragment>
	</LibraryWorkspaceHeading>
{/snippet}

<div class="flex h-full min-h-0 flex-col">
	{#if !sidebar}<div class="flex min-w-0 shrink-0 items-center gap-2.5 px-4 pt-4 md:px-6">{@render heading()}</div>{/if}
	<div class="shrink-0 px-4 pt-3 md:px-6 {sidebar ? 'md:hidden' : ''}"><SegmentedControl>{#each tabs as [value, label]}<button type="button" aria-pressed={tab === value} on:click={() => tab = value}>{$i18n.t(label)}{#if value === 'members' && group?.pending_joins}<span class="ml-1.5 inline-block size-1.5 rounded-full bg-amber-500 align-middle" aria-label={$i18n.t('{{count}} pending members', { count: group.pending_joins })}></span>{:else if value === 'requests' && group?.pending_requests}<span class="ml-1.5 inline-block size-1.5 rounded-full bg-amber-500 align-middle" aria-label={$i18n.t('{{count}} pending requests', { count: group.pending_requests })}></span>{/if}</button>{/each}</SegmentedControl></div>
	{#if sidebar && tab !== 'papers'}<div class="hidden shrink-0 px-6 py-3 md:block"><div class="flex h-9 w-56 min-w-0 items-center gap-2.5">{@render heading()}</div></div>{/if}
	{#if tab === 'papers'}
		<LibraryListToolbar bind:query placeholder={$i18n.t('Search shared papers')} tags={tagOptions} {selectedTags} tagLabel="Group tags" sidebarTags={sidebar}
			sortLabel={$i18n.t(collection === 'output' ? 'Published' : 'Shared date')} ascending={shareSort === 'oldest'} view={shareView} total={shareTotal}
			onSearch={submitSearch} onTags={(next) => { selectedTags = next; void searchShares(); }} onSort={toggleShareSort} onView={(value) => shareView = value}>
			<svelte:fragment slot="heading">{#if sidebar}{@render heading()}{/if}</svelte:fragment>
			<svelte:fragment slot="actions">
				<Tooltip content={$i18n.t('Graph')}><button aria-label={$i18n.t('Graph')} disabled={busy} on:click={() => openGraph()} class="library-action hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850"><GraphIcon className="size-3.5" /><span class="hidden md:inline">{$i18n.t('Graph')}</span></button></Tooltip>
				<button aria-label={$i18n.t('Add paper')} disabled={group?.can_share !== true} on:click={() => showShare = true} class="library-action bg-black text-white disabled:opacity-40 dark:bg-white dark:text-black"
					title={group?.can_share === false ? $i18n.t('Sharing starts when the group has at least two members. Ask a group manager to add members.') : undefined}><Plus className="size-3.5" strokeWidth="2" /><span class="hidden md:inline">{$i18n.t('Add paper')}</span></button>
			</svelte:fragment>
			<svelte:fragment slot="filters">
				<div class="w-36"><Selector bind:value={articleType} items={[{value:'',label:$i18n.t('All article types')}, ...Object.entries(libraryArticleTypes).filter(([value]) => articleTypes.includes(value as LibraryArticleType) || value === articleType).map(([value,label]) => ({value,label:$i18n.t(label)}))]} triggerClassName={compactSelector} contentClassName={compactMenu} searchEnabled={false} onSelect={() => searchShares()} ariaLabel={$i18n.t('Article type')} /></div>
				<div class="w-32"><Selector bind:value={author} items={authorItems} triggerClassName={compactSelector} contentClassName={compactMenu} onSelect={(value) => { author = value; void searchShares(); }} ariaLabel={$i18n.t('Author')} placeholder={$i18n.t('All authors')} searchPlaceholder={$i18n.t('Search')} /></div>
				<div class={sidebar ? 'md:hidden' : ''}>{@render memberFilter(sharers, (next) => filter({ sharers: next }))}</div>
				<div class="w-36"><Selector value={collection === 'output' && role ? `output:${role}` : collection} items={collectionItems} triggerClassName={compactSelector} contentClassName={compactMenu} searchEnabled={false} onSelect={(value) => { [collection, role = ''] = scopeOf(value); void searchShares(); }} ariaLabel={$i18n.t('Group papers')} placeholder={$i18n.t('All')} /></div>
				<SegmentedControl>{#each [null, 7, 15, 30] as value}<button type="button" aria-pressed={days === value} on:click={() => filterDays(value)}>{value ? $i18n.t('Last {{count}} days', { count: value }) : $i18n.t('All')}</button>{/each}</SegmentedControl>
				{#if !sidebar && group?.storage_limit}<span class="tabular-nums">{$i18n.t('Shared space {{used}} / {{limit}}', { used: formatFileSize(group.storage_used ?? 0), limit: formatFileSize(group.storage_limit) })}</span>{/if}
			</svelte:fragment>
		</LibraryListToolbar>
	{/if}
	<div class="min-h-0 flex-1 px-4 pb-5 md:px-6 {tab === 'papers' && shareView === 'timeline' ? 'flex flex-col overflow-hidden' : 'overflow-y-auto [scrollbar-gutter:stable]'} {tab === 'papers' ? '' : 'pt-3'} {tab === 'papers' && sharesRefreshing ? 'opacity-60' : ''} transition-opacity" aria-busy={busy || (tab === 'papers' && sharesRefreshing)}>
		{#if busy}<div class="flex justify-center py-12"><Spinner /></div>
		{:else if tab === 'papers'}
			{#if group?.can_share === false}<p class="mb-2 rounded-xl bg-gray-50 px-3 py-2 text-xs text-gray-500 dark:bg-gray-850">{$i18n.t('Sharing starts when the group has at least two members. Ask a group manager to add members.')}</p>{/if}
			{#snippet sharedPapers()}
			{#each shares as share, index (share.id)}
				{@const bibliography = share.bib ?? {}}
				{@const output = share.collection === 'output'}
				{@const metrics = bibliography.metrics}
				{@const venue = bibliography.venue || metrics?.journal || bibliography.venue_short}
				{@const issue = bibliography.volume ? [bibliography.volume, bibliography.issue ? `(${bibliography.issue})` : ''].join('') : bibliography.issue}
				{#if shareView === 'timeline' && share.shared_day && shares[index - 1]?.shared_day !== share.shared_day}
					<LibraryDayHeader day={share.shared_day} count={shareDayCounts[share.shared_day] ?? 0} />
				{/if}
				<div class="flex items-start gap-3 border-b border-gray-100 py-3 dark:border-gray-850">
					<div class="relative min-w-0 flex-1 pl-3.5">
						<LibraryStatusDot state={share.processing_job?.status === 'failed' ? 'failed' : share.processing_job ? 'running' : share.processing} jobStatus={share.processing_job?.status} />
						<button class="block w-full text-left text-sm font-medium leading-snug hover:text-blue-600 dark:hover:text-blue-400" disabled={Boolean(opening)} on:click={() => open(share)}><span class="line-clamp-2">{share.title}{#if share.is_new}<span class="ml-1.5 text-[10px] font-medium text-blue-600 dark:text-blue-400">{$i18n.t('Newly shared')}</span>{/if}</span></button>
						<LibraryTranslationProgress work={share.processing_job} pageCount={share.page_count} activeOnly retrying={retryingShare === share.id} onRetry={(jobId) => retryShare(share, jobId)} />
						<div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs leading-5 text-gray-500">
							{#if output}<LibraryOutputTag role={share.role} authors={share.member_authors} />{/if}
							<span class="inline-flex items-start gap-1">
								<Tooltip as="span" content={$i18n.t('Paper information')}><button type="button" aria-label={`${$i18n.t('Paper information')} · ${share.title}`}
									class="inline-flex size-5 shrink-0 items-center justify-center rounded text-gray-500 hover:bg-gray-100 hover:text-gray-900 focus-visible:ring-2 dark:hover:bg-gray-800 dark:hover:text-gray-100"
									disabled={Boolean(opening)} on:click={() => open(share, 'info')}><InfoCircle className="size-3.5" /></button></Tooltip>
								{#if bibliography.authors?.length}<span>{authorSummary(bibliography)}</span>{/if}
							</span>
							{#if bibliography.article_type}<span class="rounded-md bg-gray-100 px-1.5 py-0.5 dark:bg-gray-800">{$i18n.t(libraryArticleTypes[bibliography.article_type])}</span>{/if}
							{#if venue}<span class="max-w-full break-words">{venue}</span>{/if}
							{#if output}
								{#if share.publication_date}<time class="tabular-nums" datetime={share.publication_date} title={$i18n.t('Published')}>{share.publication_date}</time>{/if}
							{:else if bibliography.year}<span class="tabular-nums">{publicationDate(bibliography)}</span>{/if}
							{#if issue || bibliography.pages}<span class="tabular-nums">{[issue, bibliography.pages].filter(Boolean).join(', ')}</span>{/if}
							{#if metrics?.impact_factor != null}<span class="tabular-nums" title={$i18n.t('Impact factor')}>IF {metrics.impact_factor}</span>{/if}
							{#if metrics?.jcr_quartile}<span title={metrics.year ? `JCR (${metrics.year})` : undefined}>JCR {metrics.jcr_quartile}</span>{/if}
							{#if metrics?.cas_quartile}<span title={metrics.cas_year ? `${$i18n.t('CAS quartile')} (${metrics.cas_year})` : undefined}>{$i18n.t('CAS quartile')} {metrics.cas_quartile}</span>{/if}
						</div>
						{#if share.note || bibliography.summary}<p class="mt-1.5 line-clamp-2 whitespace-pre-wrap text-xs leading-relaxed text-gray-600 dark:text-gray-300" title={share.note || bibliography.summary}>{share.note || bibliography.summary}</p>{/if}
						{#if share.supplement_hit}{@const hit = share.supplement_hit}<button type="button" class="mt-1.5 flex w-full min-w-0 items-baseline gap-1.5 text-left text-xs text-gray-500 hover:text-gray-900 dark:hover:text-white" title={hit.text || hit.name} on:click={() => open(share, '', { id: hit.supplement_id, page: hit.page })}><Paperclip class="size-3 shrink-0 self-center" /><span class="max-w-[40%] shrink-0 truncate font-medium">{hit.name}</span>{#if hit.page}<span class="shrink-0 tabular-nums text-gray-400">p.{hit.page}</span>{/if}{#if hit.text}<span class="truncate">{hit.text}</span>{/if}</button>{/if}
						{#if share.tags.length}<div class="mt-2"><LibraryTagList tags={share.tags} selected={selectedTags} onTag={filterTag} /></div>{/if}
						<div class="mt-2 flex min-h-4 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-400">{#if !output}<span class="inline-flex items-center gap-1.5">{#if share.user_id && share.sharer_name}<ProfileImage userId={share.user_id} className="size-4 shrink-0" />{/if}{$i18n.t('Shared by {{name}}', { name: share.sharer_name })}</span>{#if shareView === 'list'}<time datetime={dayjs(share.created_at * 1000).toISOString()}>{share.shared_day}</time>{/if}{/if}{#if share.version > 1}<Tooltip content={$i18n.t('Updated {{date}}', { date: dayjs(share.updated_at * 1000).format('YYYY-MM-DD') })}><span class="tabular-nums">v{share.version}</span></Tooltip>{/if}<LibrarySupplementBadge summary={share.supplement_summary} onClick={() => shareAction(share, 'supplements')} />{#if share.in_library}<span class="inline-flex items-center gap-1 text-gray-500"><Check className="size-3" strokeWidth="2.5" />{$i18n.t('In my library')}</span>{/if}{#if opening === share.id}<Spinner className="size-3" />{/if}</div>
					</div>
					<WorkspaceFileMenu name={share.title} baseActions={false} disabled={Boolean(opening)} extraActions={shareActions(manager, share.in_library)} on:action={(event) => shareAction(share, event.detail)} />
				</div>
			{:else}<div class="flex flex-col items-center gap-3 py-16 text-gray-500"><UserGroup className="size-8" /><p class="text-sm">{$i18n.t(query || selectedTags.length || days || author || sharers.length || collection || articleType ? 'No results found' : 'Share a paper so the group can read and discuss it')}</p></div>{/each}
			{/snippet}
			{#if shareView === 'timeline' && timelineDays.length}
				<LibraryTimeline days={timelineDays} onSeek={seekShareDay} onLoadMore={() => searchShares(true)}
					canLoadMore={shareOffset < shareTotal} busy={sharesBusy}>
					{@render sharedPapers()}
				</LibraryTimeline>
			{:else}
				{@render sharedPapers()}
				{#if shareOffset < shareTotal}
					<div class="flex justify-center py-4"><button type="button" class="rounded-lg px-3 py-1.5 text-sm text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" disabled={sharesBusy} on:click={() => searchShares(true)}>{$i18n.t('Load More')}</button></div>
				{/if}
			{/if}
		{:else if tab === 'requests'}
			<div class="mb-3 flex items-center gap-2">
				<SegmentedControl>
					<button type="button" aria-pressed={requestsView === 'requests'} on:click={() => requestsView = 'requests'}>{$i18n.t('Share requests')}</button>
					<button type="button" aria-pressed={requestsView === 'log'} on:click={showLog}>{$i18n.t('Log')}</button>
				</SegmentedControl>
				{#if requestsView === 'requests'}
					<button type="button" class="ml-auto inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850"
						disabled={requestsBusy || Boolean(requestDecision)} on:click={() => loadShareRequests()}>
						<ArrowPath className="size-3.5" />{$i18n.t('Refresh')}
					</button>
				{/if}
			</div>
			{#if requestsView === 'log'}
				<LibraryGroupLog {groupId} {members} {manager} />
			{:else}
				{#if requestsError}<p class="py-3 text-sm text-red-600 dark:text-red-400" role="alert">{requestsError}</p>{/if}
				{#if requestsBusy && !shareRequests.length}
					<div class="flex justify-center py-10"><Spinner /></div>
				{:else}
					{#each shareRequests as proposal (proposal.id)}
						<article class="space-y-3 border-b border-gray-100 py-3 text-sm dark:border-gray-850">
							<header class="flex flex-wrap items-start justify-between gap-2">
								<div class="min-w-0">
									<h3 class="break-words font-medium">{proposal.share_title}</h3>
									<div class="mt-1 flex flex-wrap gap-x-3 text-xs text-gray-500">
										<span>{proposal.user_name}</span>
										<span>{$i18n.t(proposal.kind === 'metadata' ? 'Propose shared details edit' : 'Propose a new version')}</span>
										<time datetime={new Date(proposal.created_at * 1000).toISOString()}>{dayjs(proposal.created_at * 1000).format('YYYY-MM-DD')}</time>
									</div>
								</div>
								<Badge type={proposal.status === 'pending' ? 'info' : 'muted'} content={$i18n.t(requestStatus[proposal.status])} />
							</header>
							{#if proposal.kind === 'metadata' && proposal.changes}
								{#each Object.keys(proposal.changes) as field}
									{@const key = field as keyof LibraryShareRequestValues}
									<div>
										<h4 class="mb-1.5 text-xs font-medium text-gray-500">{$i18n.t(logFieldLabels[key] ?? key)}</h4>
										{@render approvalDiff(logValue(key, proposal.before?.[key], (label) => $i18n.t(label)), logValue(key, proposal.changes[key], (label) => $i18n.t(label)))}
									</div>
								{/each}
							{:else if proposal.kind === 'version'}
								{@render approvalDiff(proposal.version_before ? `v${proposal.version_before.version} · ${proposal.version_before.title}` : proposal.share_title, proposal.version_title || '–')}
							{/if}
							{#if proposal.reason}<p class="text-xs text-gray-500">{$i18n.t(proposal.reason)}</p>{/if}
							{@render requestTrail(proposal)}
							{#if manager && proposal.status === 'pending'}
								{@render decisionControls(proposal.id, Boolean(requestDecision), (decision) => reviewShareRequest(proposal, decision))}
							{/if}
						</article>
					{:else}
						{#if !requestsError}<p class="py-10 text-center text-sm text-gray-500">{$i18n.t('No share requests')}</p>{/if}
					{/each}
				{/if}
			{/if}
		{:else if tab === 'overview'}
			{#await import('./LibraryGroupOverview.svelte')}<div class="flex justify-center py-12"><Spinner /></div>{:then overview}
			<svelte:component this={overview.default} {groupId} {manager} affiliationKeywords={group?.settings?.affiliation_keywords ?? []}
				onKeywordsSaved={(settings) => { if (group) group = { ...group, settings }; }} onOpenShare={(id) => open({ id })} />
			{:catch reason}<p role="alert">{message(reason)}</p>{/await}
		{:else if tab === 'members'}
			<div class="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-gray-500">
				<LibraryWeekPeriod bind:period={memberPeriod} bind:customStart={memberStart} bind:customEnd={memberEnd} />
				<div class="ml-auto flex items-center gap-2"><Checkbox state={showAlumni ? 'checked' : 'unchecked'} ariaLabel={$i18n.t('Show alumni')} on:change={(event) => showAlumni = event.detail === 'checked'} /><span>{$i18n.t('Show alumni')}</span></div>
				{#if manager}<span><button type="button" class="flex items-center gap-1 rounded-lg bg-gray-100 px-2 py-1.5 text-xs font-medium dark:bg-gray-850" aria-pressed={showAdd}
						on:click={() => { showAdd = !showAdd; candidateQuery = ''; candidates = []; }}><Plus className="size-3" strokeWidth="2.5" />{$i18n.t('Add members')}</button></span>{/if}
			</div>
			{#if manager && joinRequests.length}
				<section class="mb-3 rounded-xl border p-3 {pendingJoins.length ? 'border-amber-200 dark:border-amber-500/30' : 'border-gray-100 dark:border-gray-850'}">
					<h3 class="mb-1 text-xs font-medium {pendingJoins.length ? 'text-amber-700 dark:text-amber-300' : 'text-gray-500'}">{$i18n.t(pendingJoins.length ? 'Pending members' : 'Recent members')}{#if pendingJoins.length} · {pendingJoins.length}{/if}</h3>
					{#each joinRequests as request (request.id)}
						<div class="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-gray-50 py-2 text-sm first:border-t-0 dark:border-gray-850/60">
							<ProfileImage userId={request.user_id} className="size-5 shrink-0" />
							<span class="truncate font-medium">{request.name}</span><span class="truncate text-xs text-gray-500">{request.email}</span>
							{#if request.status === 'pending'}
								<span class="text-xs text-gray-400">{dayjs(request.created_at * 1000).format('MM-DD HH:mm')}</span>
								<span class="ml-auto flex gap-1">
									<button type="button" class="rounded-lg px-2.5 py-1 text-xs hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850" disabled={Boolean(joinDecision)} on:click={() => decideJoin(request, false)}>{$i18n.t('Reject')}</button>
									<button type="button" class="inline-flex items-center gap-1 rounded-lg bg-gray-900 px-2.5 py-1 text-xs text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={Boolean(joinDecision)} on:click={() => decideJoin(request, true)}>{#if joinDecision === request.id}<Spinner className="size-3" />{/if}{$i18n.t('Approve')}</button>
								</span>
							{:else}
								<span class="ml-auto text-xs text-gray-500">{$i18n.t(decidedBy[request.status], { name: request.decided_by_name })}{#if request.decided_at} · {dayjs(request.decided_at * 1000).format('MM-DD HH:mm')}{/if}</span>
							{/if}
						</div>
					{/each}
				</section>
			{/if}
			{#if manager && showAdd}
				<div class="mb-3 rounded-xl border border-gray-100 p-3 dark:border-gray-850">
					<div class="flex items-center gap-2 rounded-lg bg-gray-50 px-3 dark:bg-gray-850"><Search className="size-4 shrink-0 text-gray-400" /><input class="min-w-0 flex-1 bg-transparent py-2 text-sm outline-none" bind:value={candidateQuery} on:input={findCandidates} placeholder={$i18n.t('Search by name or email')} aria-label={$i18n.t('Search by name or email')} /></div>
					{#each candidates as candidate (candidate.user_id)}<div class="flex items-center gap-3 px-1 py-2 text-sm">{#if candidate.user_id}<ProfileImage userId={candidate.user_id} className="size-5 shrink-0" />{/if}<span class="truncate">{candidate.name}</span><span class="truncate text-xs text-gray-500">{candidate.email}</span><button class="ml-auto shrink-0 rounded-lg px-2.5 py-1 text-xs hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => addMember(candidate.user_id)}>{$i18n.t('Add')}</button></div>
					{:else}{#if candidateQuery.trim().length >= 2}<p class="px-1 pt-2 text-xs text-gray-500">{$i18n.t('No users were found.')}</p>{/if}{/each}
				</div>
			{/if}
			<div class="overflow-x-auto"><table class="w-full min-w-[44rem] table-fixed text-left text-sm">
				<thead class="text-xs text-gray-600 dark:text-gray-400"><tr class="border-b border-gray-100 dark:border-gray-850">
					{#each sortFields as [key, label]}
						<th class="py-2 pr-3 font-medium {key === 'identity' ? 'w-32' : key === 'shares' || key === 'last' ? 'w-28' : ''}" aria-sort={memberSort === key ? (memberDescending ? 'descending' : 'ascending') : 'none'}>
							<button type="button" class="inline-flex max-w-full items-center gap-1 text-left hover:text-gray-900 dark:hover:text-white" on:click={() => sortMembers(key)}>
								<span>{$i18n.t(label)}</span><ChevronDown className={'size-3 shrink-0 ' + (memberSort === key ? memberDescending ? '' : 'rotate-180' : 'invisible')} />
							</button>
						</th>
					{/each}
					{#if manager}<th class="w-40"></th>{/if}
				</tr></thead>
				<tbody>
					{#each sortedMembers as member (member.user_id)}
						<tr class="border-b border-gray-50 dark:border-gray-850/60">
							<td class="max-w-48 py-2 pr-3"><Tooltip content={member.email} placement="top-start"><div class="flex items-center gap-2">{#if member.user_id}<ProfileImage userId={member.user_id} className="size-5 shrink-0" />{/if}<span class="truncate font-medium">{member.name}</span>{#if member.profile.status === 'alumni'}<Badge content={$i18n.t('Alumni')} />{/if}{#if member.main || member.role === 'manager'}<Badge type="info" content={$i18n.t('Admin')} />{/if}</div></Tooltip></td>
							<td class="py-1 pr-3 text-gray-600 dark:text-gray-300">{#if manager}<div class="-ml-2.5 w-32"><Selector value={member.profile.identity ?? ''} items={identityItems} searchEnabled={false} triggerClassName="{compactSelector} !bg-transparent hover:!bg-gray-100 dark:hover:!bg-gray-850" contentClassName={compactMenu} placeholder={$i18n.t('Choose identity')} ariaLabel={$i18n.t('Identity')} onSelect={(value) => setIdentity(member, value)} /></div>{:else}{member.profile.identity || '–'}{/if}</td>
							<td class="py-2 pr-3 text-left tabular-nums">{member.contributions.shares}</td>
							<td class="py-2 pr-3"><span class="flex min-w-0 flex-wrap gap-1">{#each member.contributions.topics as topic (topic.name)}<span class="max-w-full truncate rounded-md bg-gray-100 px-1.5 py-0.5 text-[11px] text-gray-600 dark:bg-gray-850 dark:text-gray-300" title={`${topic.name} · ${topic.count}`}>{topic.name}</span>{:else}<span class="text-gray-400">–</span>{/each}</span></td>
							<td class="whitespace-nowrap py-2 pr-3 text-xs tabular-nums text-gray-500">{member.contributions.last_shared_at ? new Date(member.contributions.last_shared_at * 1000 + 8 * 3600_000).toISOString().slice(0, 10) : '–'}</td>
							{#if manager}<td class="py-1"><div class="flex flex-wrap items-center justify-end">{#if member.main}<Tooltip content={$i18n.t('Only a site administrator can change or remove the main manager')}><span class="whitespace-nowrap px-2 py-1 text-xs text-gray-400">{$i18n.t('Admin')}</span></Tooltip>{:else if member.role === 'manager'}<Tooltip content={$i18n.t(hasMain || managerCount > 1 ? 'Return to member. A research group keeps at least one manager.' : 'A research group needs at least one manager')}><button class="whitespace-nowrap rounded-lg px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850" disabled={!hasMain && managerCount <= 1} on:click={() => setRole(member, 'member')}>{$i18n.t('Remove manager role')}</button></Tooltip>{:else}<Tooltip content={$i18n.t('Managers run the group in the Library: members, labels, term approvals, sharing records and co-managers. They never see personal libraries.')}><button class="whitespace-nowrap rounded-lg px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => setRole(member, 'manager')}>{$i18n.t('Make manager')}</button></Tooltip>{/if}<Tooltip content={$i18n.t('Edit manager note')}><button class="rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Edit manager note')} on:click={() => editMember(member)}><Pencil className="size-3.5" /></button></Tooltip>{#if member.user_id !== currentUserId && !member.main}<Tooltip content={$i18n.t('Remove member')}><button class="rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Remove member')} on:click={() => { removingMember = member; confirmRemoveMember = true; }}><Trash className="size-3.5" /></button></Tooltip>{/if}</div></td>{/if}
						</tr>
					{/each}
				</tbody>
			</table></div>
			{#if manager && members.some((member) => member.profile.note)}<p class="mt-3 text-xs text-gray-400">{$i18n.t('Manager notes are visible only to group managers')}</p>{/if}
		{:else}
			<LibraryGroupTerms {groupId} {manager} tables={glossaries} vocabulary={group?.settings?.guide_vocabulary ?? []}
				onSaved={(settings) => { glossaries = settings.glossaries; if (group) group = { ...group, settings }; }} />
		{/if}
	</div>
</div>
