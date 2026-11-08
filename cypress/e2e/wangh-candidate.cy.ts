const email = Cypress.env('WANGH_E2E_EMAIL');
const password = Cypress.env('WANGH_E2E_PASSWORD');

function assertCandidateUrl() {
	const baseUrl = String(Cypress.config('baseUrl') || '');
	const parsed = new URL(baseUrl);
	const expectedPort = String(Cypress.env('WANGH_E2E_PORT') || '9876');
	if (parsed.hostname !== '127.0.0.1' || parsed.port !== expectedPort) {
		throw new Error(`WangH E2E may only run against 127.0.0.1:${expectedPort}, got ${baseUrl}`);
	}
}

function validateStoredSession(expectedEmail: string) {
	const origin = new URL(String(Cypress.config('baseUrl') || '')).origin;
	return cy.getAllLocalStorage({ log: false }).then((storage) => {
		const token = storage[origin]?.token;
		if (typeof token !== 'string' || token === '') {
			throw new Error(`Candidate browser token is unavailable for ${origin}`);
		}

		return cy
			.request<{ email?: string }>({
				url: '/api/v1/auths/',
				headers: { Authorization: `Bearer ${token}` },
				failOnStatusCode: false,
				log: false
			})
			.then((response) => {
				expect(response.status, 'restored candidate session status').to.equal(200);
				expect(response.body.email, 'restored candidate session user').to.equal(expectedEmail);
			});
	});
}

let authenticatedVisitSequence = 0;

function visitAuthenticated(path: string, expectedEmail: string) {
	const origin = new URL(String(Cypress.config('baseUrl') || '')).origin;
	return cy.getAllLocalStorage({ log: false }).then((storage) => {
		const token = storage[origin]?.token;
		if (typeof token !== 'string' || token === '') {
			throw new Error(`Candidate browser token is unavailable for ${origin}`);
		}

		const authAlias = `candidateAuthBootstrap${authenticatedVisitSequence++}`;
		cy.intercept('GET', '**/api/v1/auths/').as(authAlias);
		cy.visit(path, {
			onBeforeLoad(win) {
				win.localStorage.setItem('token', token);
			}
		});
		cy.wait(`@${authAlias}`, { timeout: 30000 }).then(({ response }) => {
			expect(response?.statusCode, 'candidate page authentication status').to.equal(200);
			expect(response?.body?.email, 'candidate page authentication user').to.equal(expectedEmail);
		});
		cy.location('pathname', { timeout: 30000 }).should('not.match', /^\/auth(?:\/|$)/);
	});
}

function signInThroughBrowser() {
	if (!email || !password) {
		throw new Error('Set WANGH_E2E_EMAIL and WANGH_E2E_PASSWORD for the candidate browser E2E');
	}
	const expectedEmail = String(email);

	cy.session(
		['wangh-candidate', expectedEmail],
		() => {
			cy.intercept('GET', '**/api/config').as('candidateAuthConfig');
			cy.visit('/auth', {
				onBeforeLoad(win) {
					win.localStorage.setItem('version', '0.6.0-rc.21');
				}
			});
			cy.wait('@candidateAuthConfig', { timeout: 30000 });
			cy.get('#email').should('be.visible').and('be.enabled').type(expectedEmail);
			cy.get('#password').should('be.visible').and('be.enabled').type(password, { log: false });
			cy.get('#auth-container form button[type="submit"]').click();
			cy.location('pathname', { timeout: 30000 }).should('not.match', /^\/auth(?:\/|$)/);
			validateStoredSession(expectedEmail);
		},
		{
			validate: () => {
				validateStoredSession(expectedEmail);
			}
		}
	);
	visitAuthenticated('/', expectedEmail);
	// The route assertion above is the synchronization point.  Close the
	// optional changelog only when it is already present; avoid a fixed sleep
	// that makes the suite slower and still does not guarantee readiness.
	cy.get('body', { timeout: 30000 }).then(($body) => {
		const text = $body.text();
		if (text.includes("Okay, Let's Go!")) {
			cy.contains("Okay, Let's Go!").click();
		} else if (text.includes('确认，开始使用')) {
			cy.contains('确认，开始使用').click();
		}
	});
}

function dshDocument() {
	return cy
		.get('iframe[data-dsh-conversation]', { timeout: 60000 })
		.should(($frame) => {
			const iframe = $frame[0] as HTMLIFrameElement | undefined;
			expect(
				iframe?.contentDocument?.body?.childElementCount ?? 0,
				'DSH document body'
			).to.be.greaterThan(0);
		})
		.its('0.contentDocument')
		.should('exist');
}

function dshBody() {
	return dshDocument().its('body').should('not.be.empty').then(cy.wrap);
}

type CandidateChat = {
	id: string;
	title: string;
	chat?: Record<string, unknown>;
};

function candidateChats(): Cypress.Chainable<CandidateChat[]> {
	return cy.window().then((win) => {
		const token = win.localStorage.getItem('token');
		if (!token) throw new Error('Candidate browser token is unavailable');
		return cy
			.request<CandidateChat[]>({
				url: '/api/v1/chats/all',
				headers: { Authorization: `Bearer ${token}` },
				log: false
			})
			.its('body');
	});
}

function createCandidateDshChat(title: string): Cypress.Chainable<CandidateChat> {
	return cy.window().then((win) => {
		const token = win.localStorage.getItem('token');
		if (!token) throw new Error('Candidate browser token is unavailable');
		return cy
			.request<CandidateChat>({
				method: 'POST',
				url: '/api/v1/chats/new',
				headers: { Authorization: `Bearer ${token}` },
				body: {
					chat: {
						title,
						models: ['Deepseek v4 flash'],
						params: {},
						agentPreset: 'minimal',
						wangh_surface: 'dsh',
						history: { messages: {}, currentId: null },
						messages: [],
						tags: [],
						timestamp: Date.now()
					}
				},
				log: false
			})
			.its('body');
	});
}

function waitForNewChats(
	before: Set<string>,
	expected: number,
	attempts = 40
): Cypress.Chainable<CandidateChat[]> {
	return candidateChats().then((chats) => {
		const created = chats.filter((chat) => !before.has(chat.id));
		if (created.length === expected) return cy.wrap(created, { log: false });
		if (attempts <= 0) {
			throw new Error(`Expected ${expected} new chat(s), found ${created.length}`);
		}
		// eslint-disable-next-line cypress/no-unnecessary-waiting -- Bounded polling waits for asynchronous database projection.
		return cy.wait(500, { log: false }).then(() => waitForNewChats(before, expected, attempts - 1));
	});
}

function waitForGeneratedTitle(
	chatId: string,
	sourcePrompt: string,
	attempts = 240
): Cypress.Chainable<CandidateChat> {
	return candidateChats().then((chats) => {
		const chat = chats.find((candidate) => candidate.id === chatId);
		const title = chat?.title?.trim() ?? '';
		const normalized = title.toLocaleLowerCase();
		if (
			chat &&
			title !== sourcePrompt.trim() &&
			normalized !== '' &&
			!['new chat', 'new conversation', '新对话'].includes(normalized)
		) {
			return cy.wrap(chat, { log: false });
		}
		if (attempts <= 0) throw new Error(`Generated title did not arrive for ${chatId}`);
		// eslint-disable-next-line cypress/no-unnecessary-waiting -- OpenWebUI title generation completes independently from the main turn.
		return cy
			.wait(750, { log: false })
			.then(() => waitForGeneratedTitle(chatId, sourcePrompt, attempts - 1));
	});
}

function waitForDirectoryPath(suffix: string, attempts = 4): Cypress.Chainable<string> {
	return cy.wait('@dshDirectory', { timeout: 60000 }).then(({ response }) => {
		expect(response?.statusCode).to.equal(200);
		const path = response?.body?.result?.value?.path;
		if (typeof path === 'string' && path.endsWith(suffix)) {
			return cy.wrap(path, { log: false });
		}
		if (attempts <= 1) {
			throw new Error(`Directory ${suffix} did not become active`);
		}
		return waitForDirectoryPath(suffix, attempts - 1);
	});
}

describe('WangH candidate product surface', () => {
	before(() => assertCandidateUrl());

	it('authenticates with basic Chat tools enabled and Search disabled', () => {
		signInThroughBrowser();
		cy.intercept('POST', '**/api/tool.list').as('defaultTools');
		// A successful sign-in now lands directly on the native DSH surface.
		// `Projects` remains a dedicated management route and is covered below;
		// it is intentionally not a persistent label in the DSH conversation
		// shell.
		dshBody().find('[data-composer-card]').should('be.visible');
		cy.contains(/Open Terminal|Tool Servers|工具服务器|Integrations/i).should('not.exist');
		dshBody()
			.find('button[aria-label]')
			.filter((_, element) =>
				/Access mode|访问模式/i.test(element.getAttribute('aria-label') ?? '')
			)
			.should('be.visible')
			.and(($access) => {
				expect($access.text()).to.match(/Workspace Write/i);
			});
		dshBody()
			.find('button[aria-label]')
			.filter((_, element) => /^(Extensions|拓展)$/i.test(element.getAttribute('aria-label') ?? ''))
			.should('be.visible')
			.click();
		cy.wait('@defaultTools', { timeout: 60000 }).then(({ response }) => {
			expect(response?.statusCode).to.equal(200);
			const tools: { name: string; enabled: boolean }[] =
				response?.body?.result?.value?.tools ?? [];
			expect(tools.find((tool) => tool.name === 'web_search')).to.include({ enabled: false });
			for (const name of ['web_fetch', 'ask_user_question']) {
				expect(
					tools.find((tool) => tool.name === name),
					`${name} default`
				).to.include({ enabled: true });
			}
		});
		dshBody().find('[role="menuitem"]').filter((_, element) =>
			/^(Search|搜索)$/i.test(element.textContent?.trim() ?? '')
		).should('have.attr', 'aria-pressed', 'false');
		for (const label of [/^(Skills|技能)$/i, /^(Fetch|网页抓取)$/i, /^(Ask user|询问用户)$/i]) {
			dshBody()
				.find('[role="menuitem"]')
				.filter((_, element) => label.test(element.textContent?.trim() ?? ''))
				.should('not.exist');
		}
		dshBody()
			.find('[role="menuitem"]')
			.filter((_, element) => /PDF/i.test(element.textContent?.trim() ?? ''))
			.should('not.exist');
	});

	it('does not persist an untouched new conversation', () => {
		signInThroughBrowser();
		candidateChats().then((before) => {
			const ids = before.map((chat) => chat.id).sort();
			visitAuthenticated('/', String(email));
			dshBody().find('[data-composer-card]').should('be.visible');
			candidateChats().then((after) => {
				expect(after.map((chat) => chat.id).sort()).to.deep.equal(ids);
			});
		});
	});

	it('starts a new DSH conversation by rebinding the resident frame', () => {
		signInThroughBrowser();
		candidateChats().then((before) => {
			const beforeIds = new Set(before.map((chat) => chat.id));
			visitAuthenticated('/', String(email));
			dshBody().find('[data-composer-card]').should('be.visible');
			cy.get('iframe[data-dsh-conversation]').then(($frame) => {
				const original = $frame[0] as HTMLIFrameElement;
				const originalWindow = original.contentWindow;
				const originalSource = original.src;
				cy.get('button[aria-label="New Chat"]:visible').first().click();
				cy.location('pathname').should('eq', '/');
				dshBody().find('[data-composer-card]').should('be.visible');
				cy.get('iframe[data-dsh-conversation]').should(($current) => {
					const current = $current[0] as HTMLIFrameElement;
					expect(current.contentWindow).to.equal(originalWindow);
					expect(current.src).to.equal(originalSource);
				});
			});
			waitForNewChats(beforeIds, 0);
		});
	});

	it('keeps the native DSH frame resident when New Chat is clicked from a chat route', () => {
		signInThroughBrowser();
		createCandidateDshChat(`Resident frame ${Date.now()}`).then((chat) => {
			visitAuthenticated(`/c/${chat.id}`, String(email));
			dshBody().find('[data-composer-card]').should('be.visible');
			cy.intercept('GET', '**/_wangh/workspace*').as('residentNewChatWorkspace');
			cy.get('iframe[data-dsh-conversation]').then(($frame) => {
				const original = $frame[0] as HTMLIFrameElement;
				const originalWindow = original.contentWindow;
				const originalSource = original.src;
				cy.get('button[aria-label="New Chat"]:visible').first().click();
				cy.wait('@residentNewChatWorkspace', { timeout: 60000 })
					.its('response.statusCode')
					.should('eq', 200);
				cy.location('pathname').should('eq', '/');
				dshBody().find('[data-composer-card]').should('be.visible');
				cy.get('iframe[data-dsh-conversation]').should(($current) => {
					const current = $current[0] as HTMLIFrameElement;
					expect(current.contentWindow).to.equal(originalWindow);
					expect(current.src).to.equal(originalSource);
				});
			});
		});
	});

	it('leaves a failed historical conversation through New Chat without reloading the frame', () => {
		signInThroughBrowser();
		createCandidateDshChat(`Navigation ready ${Date.now()}`).then((first) => {
			createCandidateDshChat(`Navigation failure ${Date.now()}`).then((second) => {
				cy.window().then((win) => win.localStorage.setItem('sidebar', 'true'));
				visitAuthenticated(`/c/${first.id}`, String(email));
				dshBody().find('textarea[data-phase]').should('not.be.disabled');
				candidateChats().then((before) => {
					const beforeIds = new Set(before.map((chat) => chat.id));
					cy.intercept(
						{ method: 'GET', url: `**/chats/${second.id}/_wangh/workspace*`, times: 1 },
						{ statusCode: 503, body: { detail: 'Candidate navigation failure fixture' } }
					).as('failedHistoricalWorkspace');
					cy.get('iframe[data-dsh-conversation]').then(($frame) => {
						const original = $frame[0] as HTMLIFrameElement;
						const originalWindow = original.contentWindow;
						const originalSource = original.src;
						cy.get(`a[href="/c/${second.id}"]`).filter(':visible').first().click();
						cy.wait('@failedHistoricalWorkspace');
						cy.get('[data-dsh-surface] [role="alert"]').should('be.visible');
						cy.intercept('GET', '**/_wangh/workspace*').as('recoveredDraftWorkspace');
						cy.intercept('POST', '**/api/session.create').as('recoveredDraftNativeCreate');
						cy.intercept('POST', '**/_wangh/prepare*').as('recoveredDraftPrepare');
						cy.get('button[aria-label="New Chat"]:visible').first().click();
						cy.location('pathname').should('eq', '/');
						cy.wait('@recoveredDraftWorkspace', { timeout: 60000 })
							.its('response.statusCode')
							.should('eq', 200);
						cy.get('[data-dsh-surface] [role="alert"]').should('not.exist');
						dshBody().find('textarea[data-phase]').should('be.visible').and('not.be.disabled');
						cy.get('@recoveredDraftNativeCreate.all').should('have.length', 0);
						cy.get('@recoveredDraftPrepare.all').should('have.length', 0);
						cy.get('iframe[data-dsh-conversation]').should(($current) => {
							const current = $current[0] as HTMLIFrameElement;
							expect(current.contentWindow).to.equal(originalWindow);
							expect(current.src).to.equal(originalSource);
						});
					});
					waitForNewChats(beforeIds, 0);
				});
			});
		});
	});

	it('replaces an unavailable empty draft when New Chat is clicked again', () => {
		signInThroughBrowser();
		createCandidateDshChat(`Draft recovery ${Date.now()}`).then((chat) => {
			visitAuthenticated(`/c/${chat.id}`, String(email));
			dshBody().find('textarea[data-phase]').should('not.be.disabled');
			candidateChats().then((before) => {
				const beforeIds = new Set(before.map((item) => item.id));
				cy.intercept(
					{ method: 'GET', url: '**/chats/draft-*/_wangh/workspace*', times: 1 },
					{ statusCode: 503, body: { detail: 'Candidate draft failure fixture' } }
				).as('failedEmptyDraftWorkspace');
				cy.get('iframe[data-dsh-conversation]').then(($frame) => {
					const originalWindow = ($frame[0] as HTMLIFrameElement).contentWindow;
					cy.get('button[aria-label="New Chat"]:visible').first().click();
					cy.wait('@failedEmptyDraftWorkspace').then(({ request }) => {
						const failedDraftPath = new URL(request.url).pathname;
						cy.location('pathname').should('eq', '/');
						cy.get('[data-dsh-surface] [role="alert"]').should('be.visible');
						cy.intercept('GET', '**/chats/draft-*/_wangh/workspace*').as(
							'replacementDraftWorkspace'
						);
						cy.get('button[aria-label="New Chat"]:visible').first().click();
						cy.wait('@replacementDraftWorkspace', { timeout: 60000 }).then(
							({ request, response }) => {
								expect(response?.statusCode).to.equal(200);
								expect(new URL(request.url).pathname).not.to.equal(failedDraftPath);
							}
						);
						cy.get('[data-dsh-surface] [role="alert"]').should('not.exist');
						dshBody().find('textarea[data-phase]').should('be.visible').and('not.be.disabled');
						cy.get('iframe[data-dsh-conversation]').should(($current) => {
							expect(($current[0] as HTMLIFrameElement).contentWindow).to.equal(originalWindow);
						});
					});
				});
				waitForNewChats(beforeIds, 0);
			});
		});
	});

	it('selects and creates a folder before the first prompt without creating a chat', () => {
		signInThroughBrowser();
		cy.viewport(1280, 800);
		cy.window().then((win) => win.localStorage.setItem('sidebar', 'true'));
		candidateChats().then((before) => {
			const beforeIds = new Set(before.map((chat) => chat.id));
			const folderName = `Candidate folder ${Date.now()}`;
			cy.intercept('PUT', '**/_wangh/workspace').as('bindWorkspace');
			visitAuthenticated('/', String(email));
			dshBody()
				.find('button[aria-label]', { timeout: 60000 })
				.filter((_, element) =>
					/^(Switch workspace|切换工作区)$/i.test(element.getAttribute('aria-label') ?? '')
				)
				.should('be.visible')
				.click();
			dshBody()
				.find('button')
				.filter((_, element) =>
					/^(New folder|新建文件夹)$/i.test(element.textContent?.trim() ?? '')
				)
				.should('be.visible')
				.click();
			dshBody()
				.find('input[aria-label]')
				.filter((_, element) =>
					/^(Folder name|文件夹名称)$/i.test(element.getAttribute('aria-label') ?? '')
				)
				.type(folderName);
			dshBody()
				.find('button')
				.filter((_, element) => /^(Create|创建)$/i.test(element.textContent?.trim() ?? ''))
				.should('not.be.disabled')
				.click();
			cy.wait('@bindWorkspace', { timeout: 60000 }).then(({ request, response }) => {
				expect(request.body).to.deep.equal({
					createFolder: { name: folderName }
				});
				expect(response?.statusCode).to.equal(200);
				expect(response?.body?.folderId).to.be.a('string');
				expect(response?.body?.folderId).not.to.equal('');
				expect(response?.body?.chatPath).to.equal('/');
				const binding = response!.body;
				cy.wrap(binding, { log: false }).as('parentDirectory');
				cy.window().then((win) => {
					cy.request({
						method: 'POST',
						url: `/api/v1/wanglab/dsh/chats/${binding.chatId}/api/host.createDirectory`,
						headers: { Authorization: `Bearer ${win.localStorage.getItem('token')}` },
						body: {
							type: 'client-request',
							rpcId: `candidate-directory-${Date.now()}`,
							method: 'host.createDirectory',
							payload: { sessionId: binding.sessionId, path: binding.root, name: 'src' }
						},
						log: false
					})
						.its('body.result.ok')
						.should('eq', true);
				});
			});
			cy.get('iframe[data-dsh-conversation]').then(($frame) => {
				const original = $frame[0] as HTMLIFrameElement;
				const originalWindow = original.contentWindow;
				const originalSource = original.src;
				cy.wrap(originalWindow, { log: false }).as('directoryFrameWindow');
				dshBody()
					.contains('button[aria-label]', folderName, { timeout: 60000 })
					.should(($button) => {
						expect($button.attr('aria-label') ?? '').to.match(/^(Switch workspace|切换工作区)$/i);
					})
					.click();
				cy.get('iframe[data-dsh-conversation]').should(($current) => {
					const current = $current[0] as HTMLIFrameElement;
					expect(current.contentWindow).to.equal(originalWindow);
					expect(current.src).to.equal(originalSource);
				});
			});
			dshBody()
				.contains('button', /^(Browse subdirectories|浏览子目录)$/)
				.click();
			dshBody().contains('button', /^src$/).click();
			dshBody()
				.contains('button', /^(Use this directory|选择此目录)$/)
				.click();
			cy.wait('@bindWorkspace', { timeout: 60000 }).then(({ request, response }) => {
				expect(response?.statusCode).to.equal(200);
				expect(response?.body?.chatPath).to.equal('/');
				cy.get<{ root: string; folderId: string }>('@parentDirectory').then((parent) => {
					expect(request.body).to.deep.equal({ directory: `${parent.root}/src` });
					expect(response?.body?.root).to.equal(`${parent.root}/src`);
					expect(response?.body?.folderId).not.to.equal(parent.folderId);
					expect(response?.body?.label).to.equal(`${folderName}/src`);
					const childId = response!.body.folderId;
					cy.get(`[data-sidebar-directory="${parent.folderId}"]`).should(($parent) => {
						expect(
							$parent.find('[data-sidebar-directory]'),
							'no nested conversation groups'
						).to.have.length(0);
					});
					cy.get(`[data-sidebar-directory="${childId}"]`).should('exist');
					cy.get(`#folder-${childId}-button`).should('have.class', 'selected');
					for (let toggle = 0; toggle < 2; toggle += 1) {
						cy.contains('#sidebar-folder-button', /^\s*(Chats|对话)\s*$/)
							.find('button')
							.first()
							.click();
						cy.get(`#folder-${childId}-button`).should('have.class', 'selected');
					}
					cy.window().then((win) => {
						win.addEventListener('wangh:folder-selected', cy.stub().as('folderSelectionFromMenu'));
					});
					cy.get(`[data-sidebar-directory="${parent.folderId}"]`)
						.find('button[aria-label="Folder Menu"], button[aria-label="文件夹菜单"]')
						.click();
					cy.contains('[role="menuitem"]', /Delete folder|删除文件夹/).click();
					cy.contains('button', /Cancel|取消/).click();
					cy.get('@folderSelectionFromMenu').should('not.have.been.called');
					dshDocument().should((document) => {
						expect(
							(document.defaultView as Window & { __DSH_WORKSPACE_ROOT__?: string })
								.__DSH_WORKSPACE_ROOT__
						).to.equal(`${parent.root}/src`);
					});
				});
			});
			cy.location('pathname').should('eq', '/');
			cy.get('button[aria-label="Files"], button[aria-label="文件"]').click();
			dshBody().find('[data-workspace-file-panel]', { timeout: 60000 }).should('be.visible');
			dshBody().find('button[aria-label="Close details"], button[aria-label="关闭详情"]').click();
			dshBody().find('[data-workspace-file-panel]').should('not.exist');
			dshDocument().then((document) => {
				cy.get<Window>('@directoryFrameWindow').then((originalWindow) => {
					expect(document.defaultView, 'directory selection retains the iframe').to.equal(
						originalWindow
					);
				});
			});
			dshBody()
				.find('button[aria-label="Switch workspace"], button[aria-label="切换工作区"]')
				.click();
			dshBody()
				.find('[role="dialog"]:visible')
				.contains('button', new RegExp(`^${folderName}$`))
				.click();
			cy.wait('@bindWorkspace', { timeout: 60000 }).then(({ response }) => {
				cy.get<{ root: string; folderId: string }>('@parentDirectory').then((parent) => {
					expect(response?.body?.root).to.equal(parent.root);
					expect(response?.body?.folderId).to.equal(parent.folderId);
				});
			});
			dshBody()
				.find('button[aria-label="Switch workspace"], button[aria-label="切换工作区"]')
				.should('have.attr', 'aria-expanded', 'false')
				.and('contain.text', folderName)
				.click();
			dshBody()
				.find('[role="dialog"]:visible')
				.contains('button', /^(No folder|无文件夹)/i)
				.should('not.be.disabled')
				.click();
			cy.wait('@bindWorkspace', { timeout: 60000 }).then(({ request, response }) => {
				expect(request.body).to.deep.equal({ projectId: null, folderId: null });
				expect(response?.statusCode).to.equal(200);
			});
			dshBody().find('[data-composer-card]', { timeout: 10000 }).should('be.visible');
			waitForNewChats(beforeIds, 0);
		});
	});

	it('opens workspace management and exposes only the native DSH model selector', () => {
		signInThroughBrowser();
		cy.viewport(1280, 800);
		visitAuthenticated('/workspace', String(email));
		cy.contains('h1', /^(Workspace|工作区)$/i, { timeout: 30000 }).should('be.visible');
		cy.get('[data-project-navigator]')
			.should('be.visible')
			.then(($workspace) => {
				const search = $workspace
					.find('input[placeholder]')
					.filter((_, element) =>
						/(workspace|工作区)/i.test(element.getAttribute('placeholder') ?? '')
					);
				if (search.length > 0) {
					cy.wrap(search).should('be.visible');
					return;
				}
				cy.wrap($workspace)
					.contains(/^(No workspaces yet|尚无工作区)$/i)
					.should('be.visible');
				cy.wrap($workspace)
					.contains('button', /^(Create workspace|创建工作区)$/i)
					.should('be.visible');
			});
		cy.window().then((appWindow) => {
			cy.get('#sidebar:visible').then(($sidebar) => {
				cy.get('[data-project-navigator]').should(($workspace) => {
					const sidebar = $sidebar[0]!.getBoundingClientRect();
					const workspace = $workspace[0]!.getBoundingClientRect();
					expect(workspace.left, 'workspace starts after the sidebar').to.be.at.least(
						sidebar.right - 1
					);
					expect(workspace.right, 'workspace stays inside the viewport').to.be.at.most(
						appWindow.innerWidth + 1
					);
				});
			});
		});

		visitAuthenticated('/', String(email));
		cy.get('#model-selector-0-button').should('not.exist');
		cy.get('#messages-container').should('not.exist');
		dshBody()
			.find(
				'button[aria-haspopup="menu"][aria-label*="Select model"], button[aria-haspopup="menu"][aria-label*="选择模型"]',
				{ timeout: 30000 }
			)
			.should('be.visible');
	});

	it('switches the DSH model in place without rebuilding the conversation frame', () => {
		signInThroughBrowser();
		candidateChats().then((before) => {
			const beforeIds = new Set(before.map((chat) => chat.id));
			let workspaceRequests = 0;
			cy.intercept('GET', '**/_wangh/workspace*', () => {
				workspaceRequests += 1;
			});
			cy.intercept('POST', '**/api/session.selectModel').as('selectModel');
			visitAuthenticated('/?model=Deepseek%20v4%20flash', String(email));
			cy.get('iframe[data-dsh-conversation]', { timeout: 60000 }).then(($frame) => {
				const frame = $frame[0] as HTMLIFrameElement;
				const originalWindow = frame.contentWindow;
				const originalSource = frame.src;
				dshBody()
					.find('button[aria-haspopup="menu"][aria-label]')
					.filter((_, element) =>
						/^(Select model|选择模型)/i.test(element.getAttribute('aria-label') ?? '')
					)
					.click();
				dshBody()
					.find('[role="menuitem"]')
					.filter((_, element) => /^(Model|模型)/i.test(element.textContent?.trim() ?? ''))
					.click();
				dshBody()
					.find('[role="menuitemradio"][aria-checked="false"]', { timeout: 30000 })
					.first()
					.click();
				cy.wait('@selectModel', { timeout: 60000 }).then(({ response }) => {
					expect(response?.statusCode).to.equal(200);
					expect(response?.body?.result?.ok).to.equal(true);
				});
				cy.then(() => {
					expect(workspaceRequests, 'model selection workspace requests').to.equal(0);
				});
				cy.get('iframe[data-dsh-conversation]').should(($current) => {
					const current = $current[0] as HTMLIFrameElement;
					expect(current.contentWindow).to.equal(originalWindow);
					expect(current.src).to.equal(originalSource);
				});
			});
			waitForNewChats(beforeIds, 0);
		});
	});

	it('uses concrete per-model reasoning defaults and restores the user selection', () => {
		signInThroughBrowser();
		candidateChats().then((before) => {
			const beforeIds = new Set(before.map((chat) => chat.id));
			cy.intercept('POST', '**/api/session.selectModel').as('selectReasoningEffort');
			visitAuthenticated('/?model=ChatGPT%205.5', String(email));
			dshBody()
				.find('button[aria-haspopup="menu"][aria-label]', { timeout: 60000 })
				.filter((_, element) =>
					/^(Select model|选择模型)/i.test(element.getAttribute('aria-label') ?? '')
				)
				.should(($trigger) => {
					const label = $trigger.attr('aria-label') ?? '';
					expect(label).to.match(/ChatGPT 5\.5/i);
					expect(label).to.match(/reasoning effort low|推理等级 low/i);
					expect(label).not.to.match(/default/i);
				})
				.click();
			dshBody()
				.contains('[role="menuitem"]', /Effort|推理等级/i)
				.click();
			dshBody()
				.find('[role="menuitemradio"]')
				.filter((_, element) => /^High$/i.test(element.textContent?.trim() ?? ''))
				.should('have.attr', 'aria-checked', 'false')
				.click();
			cy.wait('@selectReasoningEffort', { timeout: 60000 }).then(({ request, response }) => {
				expect(request.body?.payload).to.deep.include({
					model: 'ChatGPT 5.5',
					reasoningEffort: 'high'
				});
				expect(response?.statusCode).to.equal(200);
				expect(response?.body?.result?.value?.selected?.reasoningEffort).to.equal('high');
			});

			visitAuthenticated('/?model=ChatGPT%204o%20mini', String(email));
			dshBody()
				.find('button[aria-haspopup="menu"][aria-label]', { timeout: 60000 })
				.filter((_, element) =>
					/^(Select model|选择模型)/i.test(element.getAttribute('aria-label') ?? '')
				)
				.should(($trigger) => {
					const label = $trigger.attr('aria-label') ?? '';
					expect(label).to.match(/ChatGPT 4o mini/i);
					expect(label).not.to.match(/reasoning effort|推理等级|default/i);
				});

			visitAuthenticated('/?model=ChatGPT%205.5', String(email));
			dshBody()
				.find('button[aria-haspopup="menu"][aria-label]', { timeout: 60000 })
				.filter((_, element) =>
					/^(Select model|选择模型)/i.test(element.getAttribute('aria-label') ?? '')
				)
				.should(($trigger) => {
					const label = $trigger.attr('aria-label') ?? '';
					expect(label).to.match(/ChatGPT 5\.5/i);
					expect(label).to.match(/reasoning effort high|推理等级 high/i);
					expect(label).not.to.match(/default/i);
				});
			waitForNewChats(beforeIds, 0);
		});
	});

	it('rebinds historical DSH conversations without rebuilding the resident frame', () => {
		signInThroughBrowser();
		createCandidateDshChat(`Candidate rebind A ${Date.now()}`).then((first) => {
			createCandidateDshChat(`Candidate rebind B ${Date.now()}`).then((second) => {
				cy.window().then((win) => win.localStorage.setItem('sidebar', 'true'));
				cy.intercept('GET', `**/api/v1/wanglab/dsh/chats/${second.id}/_wangh/workspace*`).as(
					'rebindWorkspace'
				);
				visitAuthenticated(`/c/${first.id}`, String(email));
				dshBody().find('[data-composer-card]').should('be.visible');
				cy.get('iframe[data-dsh-conversation]').then(($frame) => {
					const original = $frame[0] as HTMLIFrameElement;
					const originalWindow = original.contentWindow;
					const originalSource = original.src;
					cy.get(`a[href="/c/${second.id}"]`).filter(':visible').first().click();
					cy.location('pathname', { timeout: 30000 }).should('eq', `/c/${second.id}`);
					cy.wait('@rebindWorkspace', { timeout: 60000 })
						.its('response.statusCode')
						.should('eq', 200);
					dshBody().find('[data-composer-card]', { timeout: 60000 }).should('be.visible');
					cy.get('iframe[data-dsh-conversation]').should(($current) => {
						const current = $current[0] as HTMLIFrameElement;
						expect(current.contentWindow).to.equal(originalWindow);
						expect(current.src).to.equal(originalSource);
					});
				});
			});
		});
	});

	it('materializes one chat on the first prompt and uses the OpenWebUI generated title', () => {
		signInThroughBrowser();
		const sourcePrompt =
			'Please inspect the candidate runtime briefly and answer with exactly one short sentence; this entire instruction must not become the conversation title.';
		candidateChats().then((before) => {
			const beforeIds = new Set(before.map((chat) => chat.id));
			cy.intercept('POST', '**/api/session.prompt').as('dshPrompt');
			visitAuthenticated('/?model=ChatGPT%205.5', String(email));
			dshBody().find('[data-composer-card]').should('be.visible');
			dshBody()
				.find('textarea[data-phase]')
				.should('be.visible')
				.and('not.be.disabled')
				.click()
				.type(sourcePrompt, { delay: 1 })
				.should('have.value', sourcePrompt);
			dshBody()
				.find('button[aria-label]')
				.filter((_, element) => /Send|发送/i.test(element.getAttribute('aria-label') ?? ''))
				.should('be.visible')
				.and('not.be.disabled')
				.click();
			cy.wait('@dshPrompt', { timeout: 60000 }).then(({ response }) => {
				expect(response?.statusCode).to.equal(200);
				expect(response?.body?.result).to.deep.include({ ok: true });
				expect(response?.body?.result?.value?.accepted).to.equal(true);
			});
			cy.location('pathname', { timeout: 30000 }).should('match', /^\/c\/draft-[0-9a-f]{32}$/);
			waitForNewChats(beforeIds, 1).then(([created]) => {
				expect(created.id).to.match(/^draft-[0-9a-f]{32}$/);
				waitForGeneratedTitle(created.id, sourcePrompt).then((titled) => {
					expect(titled.title).not.to.equal(sourcePrompt);
				});
			});
			dshBody().find('[data-turn-tail]', { timeout: 180000 }).should('exist');
			const billing = /(?:Conversation ¥|对话累计 ¥)[0-9.,eE+-]+/;
			dshBody()
				.contains(billing, { timeout: 180000 })
				.should(($cost) => {
					const line = $cost.parent().text();
					expect(line).not.to.match(/Updating cost|正在更新费用/i);
				});
			dshBody().find('[data-turn-tail]').last().find('button').first().focus();
			dshBody()
				.find('[data-turn-tail]')
				.last()
				.contains('span', /(?:Cost|费用) ¥[0-9.,eE+-]+/, { timeout: 60000 })
				.should('be.visible');
			dshBody().find('[data-conversation-scroll]').should('exist');
		});
	});

	it('opens Workspace and Terminal without persisting an empty chat, then releases the PTY', () => {
		const workspacePanel = () =>
			cy
				.get('iframe[data-dsh-conversation]', { timeout: 60000 })
				.its('0.contentDocument.body')
				.find('[data-mode="workspace"] [data-workspace-file-panel]:visible', { timeout: 60000 });
		cy.viewport(900, 760);
		signInThroughBrowser();
		candidateChats().then((before) => {
			const beforeIds = new Set(before.map((chat) => chat.id));
			const uploadFolder = `upload-${Date.now()}`;
			const directoryReads: unknown[] = [];
			cy.on('fail', (error) => {
				error.message += `\nWorkspace directory responses: ${JSON.stringify(directoryReads)}`;
				throw error;
			});
			cy.intercept('POST', '**/api/host.listDirectory', (request) => {
				request.on('response', (response) => {
					const value = response.body?.result?.value;
					directoryReads.push({
						requested: request.body?.params?.path,
						status: response.statusCode,
						path: value?.path,
						home: value?.home,
						entries: value?.entries?.map((entry: { name: string }) => entry.name)
					});
				});
			}).as('dshDirectory');
			cy.intercept('POST', '**/api/host.createDirectory').as('dshCreateDirectory');
			cy.intercept('POST', '**/_wangh/workspace/upload?*').as('dshWorkspaceUpload');
			cy.intercept('POST', '**/_wangh/workspace/entry').as('dshWorkspaceEntry');
			cy.intercept('POST', '**/_wangh/terminal').as('dshTerminalCreate');
			cy.intercept('DELETE', '**/_wangh/terminal?slot=*&lease=*').as('dshTerminalClose');
			visitAuthenticated('/', String(email));
			cy.get('body').then(($body) => {
				const dismiss = $body.find('button[aria-label="Dismiss notification"]');
				if (dismiss.length > 0) cy.wrap(dismiss).click({ force: true, multiple: true });
			});
			cy.get('button[aria-label]:visible')
				.filter((_, element) => /^(Files|文件)$/i.test(element.getAttribute('aria-label') ?? ''))
				.should('be.visible')
				.click();
			cy.wait('@dshDirectory', { timeout: 60000 }).then(({ response }) => {
				expect(response?.statusCode).to.equal(200);
				const value = response?.body?.result?.value;
				const root = value?.path;
				if (typeof root !== 'string' || root === '') {
					throw new Error('Conversation workspace root is unavailable');
				}
				expect(value?.home, 'directory fence root').to.equal(root);
				const exposed = Array.isArray(value?.entries)
					? value.entries.map((entry: { name?: unknown }) => entry.name)
					: [];
				expect(exposed, 'repository directories are fenced').not.to.include.members([
					'backend',
					'src',
					'subproject',
					'.git'
				]);
				dshDocument().then((document) => {
					const expected = (
						document.defaultView as
							| (Window & {
									__DSH_WORKSPACE_ROOT__?: unknown;
							  })
							| null
					)?.__DSH_WORKSPACE_ROOT__;
					expect(expected, 'injected conversation workspace root').to.equal(root);
					cy.wrap(root, { log: false }).as('conversationWorkspaceRoot');
				});
			});
			cy.location('pathname').should('eq', '/');
			workspacePanel().should('be.visible').and('have.attr', 'data-layout', 'workspace');
			dshBody()
				.find('[data-embedded="true"]')
				.should(($frame) => {
					const frameRect = $frame[0]!.getBoundingClientRect();
					const panel = $frame.find('[data-mode="workspace"]')[0];
					if (!panel) throw new Error('Workspace details panel is unavailable');
					const panelRect = panel.getBoundingClientRect();
					expect(panelRect.width, 'workspace panel width').to.be.greaterThan(0);
					expect(panelRect.height, 'workspace panel height').to.be.greaterThan(0);
					expect(panelRect.left, 'workspace panel left edge').to.be.at.least(frameRect.left);
					expect(panelRect.right, 'workspace panel right edge').to.be.at.most(frameRect.right + 1);
				});
			workspacePanel()
				.find('button[aria-label]')
				.filter((_, element) =>
					/^(New folder|新建文件夹)$/i.test(element.getAttribute('aria-label') ?? '')
				)
				.should('be.visible')
				.click();
			workspacePanel()
				.find('input[placeholder]')
				.filter((_, element) =>
					/^(Folder name|文件夹名称)$/i.test(element.getAttribute('placeholder') ?? '')
				)
				.type(uploadFolder);
			workspacePanel()
				.find('button[aria-label]')
				.filter((_, element) =>
					/^(Create folder|创建文件夹)$/i.test(element.getAttribute('aria-label') ?? '')
				)
				.click();
			cy.wait('@dshCreateDirectory', { timeout: 60000 }).then(({ response }) => {
				expect(response?.statusCode).to.equal(200);
				expect(response?.body?.result?.ok).to.equal(true);
			});
			workspacePanel()
				.contains('button[data-workspace-entry]:visible', uploadFolder, { timeout: 60000 })
				.should('be.visible')
				.click();
			waitForDirectoryPath(`/${uploadFolder}`);
			workspacePanel()
				.find('input[type="file"][data-workspace-upload]')
				.should('not.be.disabled')
				.selectFile(
					{
						contents: Cypress.Buffer.from('workspace upload'),
						fileName: 'notes.txt',
						mimeType: 'text/plain'
					},
					{ force: true }
				);
			cy.wait('@dshWorkspaceUpload', { timeout: 60000 }).then(({ request, response }) => {
				expect(response?.statusCode).to.equal(200);
				expect(new URL(request.url).searchParams.get('directory')).to.match(
					new RegExp(`/${uploadFolder}$`)
				);
			});
			workspacePanel()
				.contains('button[data-workspace-entry]:visible', 'notes.txt', { timeout: 60000 })
				.should('be.visible')
				.click();
			workspacePanel().contains('workspace upload', { timeout: 60000 }).should('be.visible');
			cy.viewport(1200, 720);
			cy.get('body').then(($body) => {
				const dismiss = $body.find('button[aria-label="Dismiss notification"]');
				if (dismiss.length > 0) cy.wrap(dismiss).click({ force: true, multiple: true });
			});
			workspacePanel()
				.find(
					'[role="separator"][aria-label="Resize file tree"], [role="separator"][aria-label="调整文件树宽度"]'
				)
				.then(($splitter) => {
					const before = Number($splitter.attr('aria-valuenow'));
					cy.wrap($splitter).trigger('keydown', { key: 'ArrowLeft' });
					cy.wrap($splitter).should('have.attr', 'aria-valuenow', String(before - 2));
				});
			cy.screenshot('rc32-workspace-files-desktop', { capture: 'viewport' });
			cy.viewport(390, 844);
			workspacePanel().should('be.visible');
			cy.get('nav')
				.first()
				.then(($nav) => {
					const navBottom = $nav[0]!.getBoundingClientRect().bottom;
					cy.get('iframe[data-dsh-conversation]').should(($frame) => {
						expect(
							$frame[0]!.getBoundingClientRect().top,
							'Files clears the outer navigation'
						).to.be.at.least(navBottom);
					});
				});
			cy.screenshot('rc32-workspace-files-mobile', { capture: 'viewport' });
			cy.viewport(900, 760);
			workspacePanel()
				.find('button[aria-label="Close file preview"], button[aria-label="关闭文件预览"]')
				.click();
			workspacePanel().find('[data-workspace-root="true"]').should('be.visible');
			cy.get('button[aria-label="Files"], button[aria-label="文件"]').should('be.visible').click();
			dshBody().find('[data-mode="workspace"] [data-workspace-file-panel]').should('not.exist');
			cy.get('button[aria-label="Files"], button[aria-label="文件"]').should('be.visible').click();
			workspacePanel()
				.contains('button[data-workspace-entry]:visible', 'notes.txt', { timeout: 60000 })
				.should('be.visible');
			workspacePanel()
				.find('button[aria-label="Rename notes.txt"], button[aria-label="重命名 notes.txt"]')
				.click({ force: true });
			workspacePanel()
				.find('input[aria-label="Rename"], input[aria-label="重命名"]')
				.clear()
				.type('renamed.txt');
			workspacePanel().find('button[aria-label="Confirm"], button[aria-label="确认"]').click();
			cy.wait('@dshWorkspaceEntry', { timeout: 60000 }).then(({ response }) => {
				expect(response?.statusCode).to.equal(200);
				expect(response?.body?.path).to.match(/\/renamed\.txt$/);
			});
			workspacePanel()
				.find('button[aria-label="Delete renamed.txt"], button[aria-label="删除 renamed.txt"]')
				.click({ force: true });
			workspacePanel().find('button[aria-label="Confirm"], button[aria-label="确认"]').click();
			cy.wait('@dshWorkspaceEntry', { timeout: 60000 }).then(({ request, response }) => {
				expect(request.body.action).to.equal('trash');
				expect(response?.statusCode).to.equal(200);
			});
			workspacePanel()
				.find('button[data-workspace-entry]')
				.filter((_, element) => element.textContent?.includes('renamed.txt') === true)
				.should('not.exist');
			waitForNewChats(beforeIds, 0);

			cy.get('button[aria-label]:visible')
				.filter((_, element) =>
					/^(Open terminal|打开终端)$/i.test(element.getAttribute('aria-label') ?? '')
				)
				.should('be.visible')
				.click();
			cy.wait('@dshTerminalCreate', { timeout: 120000 }).then(({ request, response }) => {
				expect(request.body).to.deep.equal({ slot: 0 });
				expect(response?.statusCode).to.equal(200);
				expect(response?.body?.wsPath).to.include('?slot=0&lease=');
				expect(response?.body?.closePath).to.include('?slot=0&lease=');
			});
			dshBody()
				.find('[data-interactive-terminal][data-phase="ready"]', { timeout: 120000 })
				.should(($terminal) => {
					const rect = $terminal[0]!.getBoundingClientRect();
					expect(rect.width, 'terminal width').to.be.greaterThan(0);
					expect(rect.height, 'terminal height').to.be.greaterThan(0);
				})
				.find('.xterm-screen')
				.should('exist');
			cy.get<string>('@conversationWorkspaceRoot').then((workspaceRoot) => {
				dshBody()
					.find('[data-interactive-terminal][data-phase="ready"] .xterm-helper-textarea')
					.should('exist')
					.click({ force: true })
					.type('printf \'__WANGH_PTY__%s\\n\' "$PWD"', {
						force: true,
						parseSpecialCharSequences: false
					})
					.type('{enter}', { force: true });
				dshBody()
					.find('[data-interactive-terminal] .xterm-rows', { timeout: 30000 })
					.should(($rows) => {
						expect($rows.text(), 'PTY command output').to.contain(`__WANGH_PTY__${workspaceRoot}`);
					});
			});
			// The Workspace remains a right-side drawer while Terminal owns the
			// independent bottom row; opening either surface must not replace the other.
			dshBody().find('[data-mode="workspace"] [data-workspace-file-panel]').should('be.visible');
			dshBody().find('[data-shell-bottom] [data-terminal-dock]').should('be.visible');
			cy.get('@dshTerminalClose.all').should('have.length', 0);
			dshBody().find('button[aria-label="Close terminal"], button[aria-label="关闭终端"]').click();
			dshBody().find('[data-terminal-dock]').should('not.be.visible');
			cy.get('button[aria-label="Open terminal"], button[aria-label="打开终端"]')
				.should('be.visible')
				.click();
			dshBody()
				.find('[data-interactive-terminal][data-terminal-slot="0"][data-phase="ready"]')
				.should('be.visible');
			cy.get<string>('@conversationWorkspaceRoot').then((workspaceRoot) => {
				dshBody()
					.find('[data-interactive-terminal] .xterm-rows')
					.should(($rows) => {
						expect($rows.text(), 'retained PTY output').to.contain(`__WANGH_PTY__${workspaceRoot}`);
					});
			});
			cy.get('@dshTerminalCreate.all').should('have.length', 1);
			cy.get('@dshTerminalClose.all').should('have.length', 0);

			// A second tab is a second PTY in the same executor, addressed only by
			// the bounded slot number. Switching tabs keeps both PTYs mounted.
			dshBody()
				.find('button[aria-label]')
				.filter((_, element) =>
					/^(New terminal|新建终端)$/i.test(element.getAttribute('aria-label') ?? '')
				)
				.should('be.visible')
				.click();
			cy.wait('@dshTerminalCreate', { timeout: 120000 }).then(({ request, response }) => {
				expect(request.body).to.deep.equal({ slot: 1 });
				expect(response?.statusCode).to.equal(200);
				expect(response?.body?.wsPath).to.include('?slot=1&lease=');
				expect(response?.body?.closePath).to.include('?slot=1&lease=');
			});
			dshBody()
				.find('[data-interactive-terminal][data-terminal-slot="1"][data-phase="ready"]', {
					timeout: 120000
				})
				.should('be.visible');
			dshBody()
				.find('[role="tab"]')
				.filter((_, element) => /^(Terminal 1|终端 1)$/i.test(element.textContent?.trim() ?? ''))
				.click();
			dshBody().find('[data-interactive-terminal][data-terminal-slot="0"]').should('be.visible');
			dshBody()
				.find('[data-interactive-terminal][data-terminal-slot="1"]')
				.should('not.be.visible');
			dshBody()
				.find('[role="tab"]')
				.filter((_, element) => /^(Terminal 2|终端 2)$/i.test(element.textContent?.trim() ?? ''))
				.click();
			dshBody().find('[data-interactive-terminal][data-terminal-slot="1"]').should('be.visible');
			dshBody()
				.find('button[aria-label]')
				.filter((_, element) =>
					/^(Close terminal 2|关闭终端 2)$/i.test(element.getAttribute('aria-label') ?? '')
				)
				.click();
			cy.wait('@dshTerminalClose', { timeout: 60000 }).then(({ request, response }) => {
				const url = new URL(request.url);
				expect(url.searchParams.get('slot')).to.equal('1');
				const lease = url.searchParams.get('lease');
				expect(lease).to.be.a('string');
				expect(lease).not.to.equal('');
				expect(response?.statusCode).to.equal(204);
			});
			dshBody().find('[data-interactive-terminal][data-terminal-slot="1"]').should('not.exist');
			dshBody()
				.find('[role="tab"][aria-selected="true"]')
				.should(($tab) => {
					expect($tab.text().trim()).to.match(/^(Terminal 1|终端 1)$/i);
				});
			dshBody()
				.find('button[aria-label]')
				.filter((_, element) =>
					/^(Close terminal 1|关闭终端 1)$/i.test(element.getAttribute('aria-label') ?? '')
				)
				.click();
			cy.wait('@dshTerminalClose', { timeout: 60000 }).then(({ request, response }) => {
				const url = new URL(request.url);
				expect(url.searchParams.get('slot')).to.equal('0');
				const lease = url.searchParams.get('lease');
				expect(lease).to.be.a('string');
				expect(lease).not.to.equal('');
				expect(response?.statusCode).to.equal(204);
			});
			dshBody()
				.find('[data-terminal-dock]')
				.should('not.be.visible')
				.and('have.attr', 'aria-hidden', 'true');
			dshBody().find('[data-mode="workspace"] [data-workspace-file-panel]').should('be.visible');
			waitForNewChats(beforeIds, 0);
		});
	});

	it('uses Responses native web_search for current-news requests', () => {
		signInThroughBrowser();
		cy.intercept('POST', '**/api/session.prompt').as('searchPrompt');
		cy.intercept('POST', '**/api/tool.select').as('enableSearch');
		visitAuthenticated('/?model=ChatGPT%205.5', String(email));
		dshBody().find('button[aria-label]').filter((_, element) =>
			/^(Extensions|拓展)$/i.test(element.getAttribute('aria-label') ?? '')
		).click();
		dshBody().find('[role="menuitem"]').filter((_, element) =>
			/^(Search|搜索)$/i.test(element.textContent?.trim() ?? '')
		).should('have.attr', 'aria-pressed', 'false').click();
		cy.wait('@enableSearch').its('response.body.result.ok').should('eq', true);
		dshBody()
			.find('textarea[data-phase]')
			.should('be.visible')
			.and('not.be.disabled')
			.type('请务必调用 web_search 联网搜索今天马斯克的最新新闻，并用中文列出来源。', { delay: 1 });
		dshBody()
			.find('button[aria-label]')
			.filter((_, element) => /Send|发送/i.test(element.getAttribute('aria-label') ?? ''))
			.click();
		cy.wait('@searchPrompt', { timeout: 60000 }).then(({ response }) => {
			expect(response?.statusCode).to.equal(200);
			expect(response?.body?.result).to.deep.include({ ok: true });
			expect(response?.body?.result?.value?.accepted).to.equal(true);
		});
		dshBody()
			.find('[data-tool="web_search"][data-state="ok"]', { timeout: 180000 })
			.should('have.length.greaterThan', 0);
		dshBody()
			.find('[data-assistant-model]', { timeout: 180000 })
			.should('be.visible')
			.and(($messages) => {
				expect($messages.last().text().trim().length).to.be.greaterThan(20);
			});
		dshBody()
			.find('button[aria-label^="Stop"], button[aria-label^="停止"]', { timeout: 180000 })
			.should('not.exist');
		dshBody().find('[data-chat-flow-kind="turn-error"]:visible').should('not.exist');
	});

	it('keeps native search and fetch enabled across provider protocols', () => {
		signInThroughBrowser();
		const models = [
			'ChatGPT 5.5',
			'Claude sonnet 5',
			'gemini-4-argon',
			'Grok 4.5',
			'Deepseek v4 flash'
		];

		models.forEach((model, index) => {
			const catalogAlias = `providerToolCatalog${index}`;
			cy.intercept('POST', '**/api/tool.list').as(catalogAlias);
			visitAuthenticated(`/?model=${encodeURIComponent(model)}`, String(email));
			dshBody()
				.find('button[aria-label]')
				.filter((_, element) =>
					/^(Extensions|拓展)$/i.test(element.getAttribute('aria-label') ?? '')
				)
				.should('be.visible')
				.click();
			dshBody()
				.find('[role="menuitem"]')
				.filter((_, element) => /^(Search|搜索)$/i.test(element.textContent?.trim() ?? ''))
				.should('have.attr', 'aria-pressed', 'false');
			cy.wait(`@${catalogAlias}`, { timeout: 60000 }).then(({ response }) => {
				expect(response?.statusCode, `${model} Tool catalog status`).to.equal(200);
				expect(response?.body?.result?.ok, `${model} Tool catalog result`).to.equal(true);
				const tools: { name: string; enabled: boolean }[] =
					response?.body?.result?.value?.tools ?? [];
				for (const name of ['web_search', 'web_fetch']) {
					expect(
						tools.find((tool) => tool.name === name),
						`${model} ${name}`
					).to.include({ enabled: name !== 'web_search' });
				}
			});
			dshBody().find('textarea[data-phase]').should('be.visible').and('not.be.disabled');
		});
	});
});
