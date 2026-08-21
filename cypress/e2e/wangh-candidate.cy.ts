const email = Cypress.env('WANGH_E2E_EMAIL');
const password = Cypress.env('WANGH_E2E_PASSWORD');

function assertCandidateUrl() {
	const baseUrl = String(Cypress.config('baseUrl') || '');
	const parsed = new URL(baseUrl);
	if (parsed.hostname !== '127.0.0.1' || parsed.port !== '9876') {
		throw new Error(`WangH E2E may only run against 127.0.0.1:9876, got ${baseUrl}`);
	}
}

function signInThroughBrowser() {
	if (!email || !password) {
		throw new Error('Set WANGH_E2E_EMAIL and WANGH_E2E_PASSWORD for the candidate browser E2E');
	}

	cy.visit('/auth');
	cy.window().then((win) => win.localStorage.setItem('version', '0.6.0-rc.1'));
	cy.get('#email').should('be.visible').type(email);
	cy.get('#password').should('be.visible').type(password, { log: false });
	cy.get('#auth-container form button[type="submit"]').click();
	cy.location('pathname', { timeout: 30000 }).should('not.eq', '/auth');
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

function ensureCandidateProject() {
	return cy.window().then((win) => {
		const token = win.localStorage.getItem('token');
		if (!token) throw new Error('Candidate browser token is unavailable');
		const headers = { Authorization: `Bearer ${token}` };
		return cy
			.request<{ items: Array<{ archived: boolean }> }>({
				url: '/api/v1/wanglab/agents/projects',
				headers
			})
			.then(({ body }) => {
				if (body.items.some((project) => !project.archived)) return;
				return cy.request({
					method: 'POST',
					url: '/api/v1/wanglab/agents/projects',
					headers,
					body: {
						name: 'WangH E2E Workspace',
						description: 'Candidate-only DSH workspace viewer fixture',
						quota_bytes: 2 * 1024 ** 3
					}
				});
			});
	});
}

type RpcEnvelope = {
	rpcId?: unknown;
	payload?: { path?: unknown };
};

function rpcEnvelope(req: { body: unknown }): RpcEnvelope {
	const body = typeof req.body === 'string' ? JSON.parse(req.body) : req.body;
	return typeof body === 'object' && body !== null ? (body as RpcEnvelope) : {};
}

function installDshWorkspaceFixtures() {
	cy.intercept('POST', '**/api/host.listDirectory', (req) => {
		const envelope = rpcEnvelope(req);
		const requestedPath = envelope.payload?.path;
		const root = typeof requestedPath === 'string' && requestedPath ? requestedPath : '/workspace';
		req.reply({
			statusCode: 200,
			body: {
				type: 'server-response',
				rpcId: envelope.rpcId,
				result: {
					ok: true,
					value: {
						path: root,
						home: root,
						crumbs: [
							{
								name: root.split('/').filter(Boolean).pop() || 'workspace',
								path: root,
								hidden: false
							}
						],
						entries: [
							{
								name: 'agent-runtime.ts',
								path: `${root}/agent-runtime.ts`,
								hidden: false,
								kind: 'file',
								size: 73
							},
							{
								name: 'billing-report.pdf',
								path: `${root}/billing-report.pdf`,
								hidden: false,
								kind: 'file',
								size: 15
							}
						],
						truncated: false
					}
				}
			}
		});
	}).as('dshDirectory');

	cy.intercept('POST', '**/api/host.readFile', (req) => {
		const envelope = rpcEnvelope(req);
		const path = typeof envelope.payload?.path === 'string' ? envelope.payload.path : '';
		const pdf = path.endsWith('.pdf');
		req.reply({
			statusCode: 200,
			body: {
				type: 'server-response',
				rpcId: envelope.rpcId,
				result: {
					ok: true,
					value: pdf
						? {
								path,
								mediaType: 'application/pdf',
								encoding: 'base64',
								content: 'JVBERi0xLjQKJSVFT0YK',
								size: 15
							}
						: {
								path,
								mediaType: 'text/typescript',
								encoding: 'utf8',
								content: 'export const runtime = "DSH";\nexport const billing = "New API";',
								size: 65
							}
				}
			}
		});
	}).as('dshReadFile');
}

describe('WangH candidate product surface', () => {
	before(() => assertCandidateUrl());

	it('authenticates in the browser and keeps legacy tool surfaces removed', () => {
		signInThroughBrowser();
		// A successful sign-in now lands directly on the native DSH surface.
		// `Projects` remains a dedicated management route and is covered below;
		// it is intentionally not a persistent label in the DSH conversation
		// shell.
		dshBody().find('[data-composer-card]').should('be.visible');
		cy.contains(/Open Terminal|Tool Servers|工具服务器|Integrations/i).should('not.exist');
	});

	it('opens project management and exposes only the native DSH model selector', () => {
		signInThroughBrowser();
		cy.visit('/projects');
		cy.contains('Projects', { timeout: 30000 }).should('be.visible');
		cy.get('input[placeholder*="project" i], input[placeholder*="项目" i]').should('exist');

		cy.visit('/');
		cy.get('#model-selector-0-button').should('not.exist');
		cy.get('#messages-container').should('not.exist');
		dshBody()
			.find('button', { timeout: 30000 })
			.filter((_, element) => /ChatGPT|Claude|DeepSeek|Gemini|GPT/i.test(element.textContent ?? ''))
			.should('be.visible');
	});

	it('renders the native DSH composer and sends through session.prompt', () => {
		signInThroughBrowser();
		cy.intercept('POST', '**/api/session.prompt').as('dshPrompt');
		cy.visit('/');
		dshBody().find('[data-composer-card]').should('be.visible');
		dshBody()
			.find('textarea[data-phase]')
			.should('be.visible')
			.and('not.be.disabled')
			.click()
			.type('WangH browser smoke', { delay: 20 })
			.should('have.value', 'WangH browser smoke');
		dshBody()
			.find('button[aria-label]')
			.filter((_, element) => /Send|发送/i.test(element.getAttribute('aria-label') ?? ''))
			.should('be.visible')
			.and('not.be.disabled')
			.click();
		cy.wait('@dshPrompt', { timeout: 60000 }).its('response.statusCode').should('eq', 200);
		dshBody().find('[data-conversation-scroll]').should('exist');
	});

	it('uses the native DSH workspace, code reader, and PDF viewer', () => {
		signInThroughBrowser();
		installDshWorkspaceFixtures();
		ensureCandidateProject();
		cy.visit('/projects');
		cy.get('[data-project-id]', { timeout: 30000 }).first().click();

		// Workspace is the resident details drawer, not a replacement for Chat.
		// The surface query opens it once while the conversation and composer
		// remain mounted in the center column.
		dshBody().find('[data-mode="workspace"]', { timeout: 60000 }).should('be.visible');
		dshBody()
			.find('[data-mode="workspace"] [data-workspace-file-panel]')
			.should('be.visible')
			.and('have.attr', 'data-layout', 'workspace');
		dshBody().find('[data-conversation-scroll]').should('be.visible');
		dshBody().find('[data-composer-card]').should('be.visible');

		dshBody().contains('button', 'agent-runtime.ts').click();
		cy.wait('@dshReadFile');
		dshBody()
			.find('[data-read]')
			.should('contain.text', 'export const runtime')
			.and('contain.text', 'DSH');

		dshBody().contains('button', 'billing-report.pdf').click();
		cy.wait('@dshReadFile');
		dshBody().find('[data-pdf-preview]').should('be.visible');
		dshBody().find('[data-workspace-file-panel]').should(($panel) => {
			const panel = $panel[0] as HTMLElement;
			const browser = panel.querySelector('aside');
			const viewer = panel.querySelector('section');
			expect(browser, 'workspace explorer').not.to.equal(null);
			expect(viewer, 'workspace viewer').not.to.equal(null);
			const panelBox = panel.getBoundingClientRect();
			const browserBox = browser!.getBoundingClientRect();
			const viewerBox = viewer!.getBoundingClientRect();
			expect(viewerBox.width, 'workspace viewer width').to.be.greaterThan(0);
			if (panelBox.width <= 480) {
				expect(viewerBox.top, 'narrow drawer viewer below explorer').to.be.at.least(
					browserBox.bottom - 1
				);
			}
		});
		dshBody()
			.find('[data-pdf-preview] iframe')
			.should('have.attr', 'src')
			.and('include', '#toolbar=1');

		cy.viewport(390, 844);
		dshBody().find('[data-workspace-file-panel]').should(($panel) => {
			const panel = $panel[0] as HTMLElement;
			const browser = panel.querySelector('aside');
			const viewer = panel.querySelector('section');
			expect(browser, 'mobile explorer').not.to.equal(null);
			expect(viewer, 'mobile viewer').not.to.equal(null);
			const browserBox = browser!.getBoundingClientRect();
			const viewerBox = viewer!.getBoundingClientRect();
			expect(viewerBox.top, 'viewer below explorer').to.be.at.least(browserBox.bottom - 1);
			expect(panel.scrollWidth, 'workspace horizontal overflow').to.be.at.most(panel.clientWidth + 1);
		});
		dshBody().find('[data-composer-card]').should('be.visible');
	});
});
