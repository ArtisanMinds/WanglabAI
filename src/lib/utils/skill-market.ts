/**
 * Public tasks and editable examples for the bundled Work Skills. `keywords`
 * are search terms in both languages and are not translated.
 */
export const MARKET_SKILLS = [
	{
		id: 'professional-search', category: 'diagrams', icon: 'research',
		keywords: ['专业搜索', '金融', '企业', '学术', '法律', '宏观', '汽车', '装修', 'professional', 'research'],
		name: 'Professional search',
		description: 'Search specialist datasets for financial, company, academic, automotive, macroeconomic, legal and renovation questions.',
		input: 'A specific question, exact entity names, requested indicators and time range.',
		output: 'Relevant data and source references, retaining dates, units and data definitions.',
		examples: [
			{ title: 'Financial and macroeconomic data', prompt: 'Retrieve financial indicators and market data, or macroeconomic indicators such as GDP, CPI, employment and trade. Specify the entities, region and time range.' },
			{ title: 'Company information and risks', prompt: 'Look up company registration, operations, intellectual property, litigation and penalties using full company names or registration codes.' },
			{ title: 'Academic literature', prompt: 'Find overseas English academic papers on a specific topic, with titles, authors, abstracts, publication dates and source links.' },
			{ title: 'Vehicle specifications and sales', prompt: 'Compare vehicle specifications, or retrieve sales by brand, series, region and month.' },
			{ title: 'Laws, cases and citation verification', prompt: 'Find laws and court cases, check legal validity, or verify the accuracy of citations in a legal document.' },
			{ title: 'Home renovation', prompt: 'Find renovation diaries, design examples, practical guides, questions and answers, or local renovation companies.' }
		]
	},
	{
		id: 'investment-assistant',
		category: 'diagrams',
		icon: 'charts',
		keywords: ['投资助手', '财报', '财务报表', '研报', '投资建议', '同行对比', '投研', '个股', '股票', '证券', '自选股', '自选清单', '盘后', 'financial report', 'financial statements', 'earnings', 'investment', 'watchlist', 'stock', 'ticker'],
		name: 'Personal Investment Assistant',
		description: 'Look up financial statements, compare companies, and review investments against your own goals.',
		input: 'A security, reporting period, watchlist, or personal investment question.',
		output: 'A sourced answer, or a research report in HTML and PDF.',
		examples: [
			{ enableSubagents: true, title: 'Analyze financial statements', prompt: "Analyze the company's five most recent annual reports for asset quality, liabilities, cash flows, profitability and operating efficiency, and find the causes of major changes, including policy, regional and industry factors. Update with the latest disclosures and external views, estimate the next one to two years under different scenarios, rank the main risks, and give a rating and investment recommendation with the conditions that would change it. Cite filings and check the financial impact of material legal matters." },
			{ enableSubagents: true, title: 'Compare industry peers', prompt: 'Compare the companies I name over the same reporting period. Explain the most important differences in profitability, cash flow and valuation, their causes and whether they are likely to last. Conclude which company is stronger in which respects, and produce a sourced report in HTML and PDF.' },
			{ title: 'Research a company', prompt: 'Research the domestic or overseas company I name. Identify its legal entity and jurisdiction, then check its business, disclosures and material risks using dated sources.' },
			{ title: 'Discuss my investment choices', prompt: 'Help me assess my investment choices using my goals, time horizon and tolerance for losses. Explain which financial evidence supports each option and what would change your view.' },
			{ title: 'Set up my watchlist', prompt: 'Help me set up my watchlist in this folder. Use the securities and topics I provide and prepare a first brief for the one I choose.' },
			{ title: 'Update a stock brief', prompt: 'Update the brief for the security I choose. Compare the latest disclosures and figures with the previous brief and link the sources of any changes.' },
			{ title: 'Review the market close', prompt: 'Review the last trading session for the securities I choose. Separate price moves, new disclosures, and earlier context, and show the actual trading date.' }
		]
	},
	{
		id: 'drawio-diagram',
		category: 'diagrams',
		keywords: ['流程图', '架构图', '系统图', '结构图', '示意图', '方法图', '框图', '拓扑图', '时序图', '技术路线图', '画图', 'flowchart', 'diagram', 'architecture', 'drawio', 'draw.io', 'uml'],
		name: 'Draw.io diagrams',
		icon: 'diagram',
		description: 'Create editable flowcharts, system diagrams, and research method diagrams.',
		input: 'A process, system structure, paper, or reference diagram.',
		output: 'Editable Draw.io source and an SVG preview.',
		examples: [
			{
				title: 'Method diagram',
				prompt: 'Turn the method in the attached paper into a clear 2D flowchart. Keep the original terminology and relationships. Save editable Draw.io source and an SVG preview in this workspace.'
			}
		]
	},
	{
		id: 'excalidraw-diagram',
		category: 'diagrams',
		keywords: ['白板', '手绘', '草图', '思维导图', '脑图', '头脑风暴', '关系图', '模块图', 'whiteboard', 'sketch', 'mind map', 'brainstorm', 'excalidraw'],
		name: 'Excalidraw diagrams',
		icon: 'sketch',
		description: 'Organize ideas and system relationships as an editable whiteboard diagram.',
		input: 'Notes, a process description, or a list of modules and relationships.',
		output: 'Editable Excalidraw source and an SVG preview.',
		examples: [
			{
				title: 'System whiteboard',
				prompt: 'Draw a 2D whiteboard diagram of the system in these notes. Group related modules, label the connections, and keep the diagram readable. Save editable Excalidraw source and an SVG preview in this workspace.'
			}
		]
	},
	{
		id: 'smart-charts',
		category: 'diagrams',
		keywords: ['图表', '可视化', '数据分析', '柱状图', '折线图', '饼图', '散点图', '直方图', '箱线图', '趋势', '统计', '表格', 'excel', 'csv', 'json', 'chart', 'visualization', 'data analysis', 'dashboard'],
		name: 'Data Charts',
		icon: 'charts',
		description: 'Explore spreadsheet data and create interactive charts with traceable results.',
		input: 'Excel, CSV, or JSON files and the comparison or trend to explore.',
		output: 'Interactive HTML charts, data summaries, and concise findings.',
		examples: [
			{
				title: 'Compare groups',
				prompt: 'Compare the groups in the attached spreadsheet. Check the columns and units, choose an appropriate aggregation, and generate an interactive bar chart with a concise explanation based on the actual results. Preserve the source data and save the HTML in this workspace.'
			},
			{
				title: 'Explore trends',
				prompt: 'Analyze trends in the attached data over time. Check missing values and date ranges, generate an interactive line chart, and summarize the main changes with the actual values. Save the HTML and the analysis in this workspace.'
			},
			{
				title: 'Inspect distributions',
				prompt: 'Inspect the distributions in this dataset. Choose histograms or box plots suited to the numeric columns, identify outliers and missing values, and deliver interactive HTML charts with concise explanations. Preserve the original data.'
			}
		]
	},
	{
		id: 'ppt-gen',
		category: 'writing',
		keywords: ['ppt', 'pptx', 'powerpoint', '幻灯片', '演示文稿', '课件', '汇报', '答辩', '组会', '路演', '发布会', '模板', 'keynote', 'slides', 'presentation', 'deck'],
		name: 'PPT Generator',
		icon: 'slides',
		description: 'Turn research, ideas, and reference material into an editable presentation.',
		input: 'Topic, audience, slide count, visual style, and source material.',
		output: 'Editable PPTD project, PowerPoint, speaker notes, and slide previews.',
		examples: [
			{
				title: 'Research update',
				prompt: 'Create an 8-slide research update from the attached paper for a 10-minute lab meeting. Use a clean white layout, explain the method with a diagram, and retain the original results and sources. Include speaker notes, an editable project, and a PowerPoint file.'
			},
			{
				title: 'Product presentation',
				prompt: 'Create an 8-slide introduction to the Xiaomi YU7. Find product images and verified specifications online. Use full-slide photographs, concise titles, and a restrained product-launch style. Include image sources, the editable project, and PowerPoint.'
			},
			{
				title: 'Adapt a template',
				prompt: 'Use the attached PowerPoint template to present this project proposal in 12 slides. Preserve its fonts, colors, and master layouts. Organize the content into problem, solution, evidence, and next steps, and save a new editable PowerPoint.'
			},
			{
				title: 'Thesis defense',
				prompt: 'Build a 15-slide thesis defense from these chapters for a 15-minute talk. Focus on the research question, methods, evidence, and limitations. Redraw the method as editable shapes and include a speaking outline and PowerPoint.'
			},
			{
				title: 'Live presentation',
				prompt: 'Turn these notes into a 6-slide live demonstration. Use a dark background, large readable text, and one key point per slide. Add click-triggered fade-in and fly-in animations to the main elements. Include speaker notes and generate the editable PPTD project and PowerPoint locally.'
			}
		]
	},
	{
		id: 'paper-write',
		category: 'writing',
		keywords: ['论文', '毕业论文', '学位论文', '开题报告', '文献综述', '摘要', '引言', '润色', '参考文献', '引用', '大纲', '学术', '投稿', 'bibtex', 'latex', 'thesis', 'paper', 'academic', 'literature review', 'citation'],
		name: 'Paper writing',
		icon: 'paper',
		description: 'Build a clear argument, develop chapters, and refine academic writing with traceable sources.',
		input: 'Research question, outline, draft, data, and reference papers.',
		output: 'Revised writing, verified references, and focused revision notes.',
		examples: [
			{
				title: 'Outline review',
				prompt: 'Review this thesis outline. Check whether the research question, methods, evidence, and conclusions connect logically. Identify missing or repeated sections, then propose a revised outline suited to the discipline.'
			},
			{
				title: 'Methods and experiments',
				prompt: 'Use the reference paper to organize my experimental chapter. Work from my methods, datasets, and results; explain the setup, comparisons, and limitations. Keep every reported value and mark any missing evidence.'
			},
			{
				title: 'Literature review',
				prompt: 'Write a literature review from these papers for my research question. Compare their theoretical perspectives, methods, and findings, identify the research gap, and retain a traceable citation for each substantive claim.'
			},
			{
				title: 'Introduction and abstract',
				prompt: 'Draft an introduction and a 300-word abstract using my outline, completed chapters, and references. State the research question, method, findings, and contribution without adding unreported results.'
			},
			{
				title: 'Academic revision',
				prompt: 'Revise this chapter for clarity and a natural academic voice. Remove repetitive transitions and vague claims while preserving the argument, terminology, citations, and data. Return the revised text and the main changes.'
			},
			{
				title: 'References and BibTeX',
				prompt: 'Find representative papers on RLHF and verify their titles, authors, dates, and links. Briefly compare their contributions, then provide BibTeX entries. Mark any bibliographic field you cannot verify.'
			},
			{
				title: 'Extract presentation material',
				prompt: 'Extract the research question, contributions, method, key figures, results, and limitations from this paper. Include page or figure references and organize the material into an outline for a thesis defense.'
			}
		]
	},
	{
		id: 'patent-write',
		category: 'writing',
		keywords: ['专利', '发明专利', '实用新型', '权利要求', '说明书', '交底书', '技术方案', '附图', 'patent', 'claims', 'invention', 'specification'],
		name: 'Patent writing',
		icon: 'patent',
		description: 'Develop a technical solution into precise claims, a complete specification, and consistent drawings.',
		input: 'Technical disclosure, distinguishing features, drawings, and reference patents.',
		output: 'Claims, abstract, specification, editable drawings, and review notes.',
		examples: [
			{
				title: 'Complete patent draft',
				prompt: 'Write a complete invention patent draft from this technical disclosure, including title, abstract, background, invention summary, claims, drawing descriptions, and detailed embodiments. Keep terminology and reference numbers consistent and mark missing technical information.'
			},
			{
				title: 'Refine the title',
				prompt: 'Refine this patent title around the actual technical solution. Remove overly broad language and provide three precise alternatives with the scope each emphasizes.'
			},
			{
				title: 'Abstract and background',
				prompt: 'Write the abstract and background for this technical solution. Clearly connect the existing technical problem to the proposed approach, using only supported facts and identified references.'
			},
			{
				title: 'Technical solution and effects',
				prompt: 'Draft the invention summary from this disclosure. Connect each technical feature to the problem it addresses and explain its supported beneficial effects without inventing test results.'
			},
			{
				title: 'Independent and dependent claims',
				prompt: 'Draft one independent claim and a coherent set of dependent claims for this solution. Identify the essential features, check the dependency chain, and verify support in the description.'
			},
			{
				title: 'Patent drawings',
				prompt: 'Create black-and-white patent drawings for this system with Chinese labels. Use consistent reference numbers, provide an editable Draw.io source, and write the corresponding drawing descriptions.'
			},
			{
				title: 'Detailed embodiments',
				prompt: 'Expand the detailed embodiments using this solution and its drawings. Explain the components, steps, relationships, and alternatives in an implementable sequence, matching every reference number.'
			},
			{
				title: 'Consistency review',
				prompt: 'Review this complete patent draft for inconsistent terminology, unsupported claims, numbering errors, and contradictions between the description and drawings. Provide a correction list with locations and proposed revisions.'
			},
			{
				title: 'Reference patent analysis',
				prompt: 'Analyze how this reference patent organizes its claims, technical explanation, and embodiments. Apply that structure to my own technical solution while preserving its distinct features.'
			}
		]
	},
	{
		id: 'video-production',
		category: 'media',
		keywords: ['视频', '动画', '宣传片', '短视频', '讲解视频', '科普视频', '片头', '剪辑', '字幕', '竖屏', 'mp4', 'video', 'motion', 'promo', 'explainer', 'animation'],
		name: 'Video Production',
		icon: 'video',
		description: 'Create motion videos, product promos, and explainers with editable scenes and a locally rendered MP4.',
		input: 'A brief, script, reference material, or existing footage, with duration and aspect ratio.',
		output: 'MP4 video, editable HTML project, storyboard, cover, and frame previews.',
		examples: [
			{
				title: 'Product promo video',
				prompt: 'Create a 12-second product promo from this brief in 16:9. Use concise on-screen text, clear visual hierarchy, and restrained motion. Preserve the supplied facts. Render an MP4 locally and deliver the editable HTML, storyboard, cover, and frame previews in this workspace.'
			},
			{
				title: 'Research explainer video',
				prompt: 'Turn these research notes into a 20-second animated explainer for a general audience. Use three scenes to explain the question, method, and finding, keeping all numbers and sources accurate. Deliver a locally rendered MP4, editable HTML, storyboard, and previews.'
			},
			{
				title: 'Vertical motion video',
				prompt: 'Create a 10-second 9:16 motion video from these key points. Use readable Chinese typography and simple animated graphics, keeping titles clear of platform overlays. Deliver the MP4, editable HTML, storyboard, cover, and previews. Keep it silent.'
			},
			{
				title: 'Edit existing footage',
				prompt: 'Edit the attached footage into a concise video. Inspect the real media, propose a sequence and trim points, preserve the source files, and add subtitles only from the supplied transcript. Save a new MP4 and an edit list, and report the actual duration, dimensions, and audio tracks.'
			}
		]
	},
	{
		id: 'short-drama',
		category: 'media',
		keywords: ['短剧', '微短剧', '剧本', '编剧', '分镜', '故事板', '剧集', '角色', '小说改编', '提示词', 'script', 'screenplay', 'storyboard', 'drama', 'episode'],
		name: 'Drama Skills',
		icon: 'drama',
		description: 'Develop an idea or source material into episode scripts, visual references, storyboards, and image or video prompts.',
		input: 'An idea, source story, existing script, or drama project with your audience and style.',
		output: 'Editable scripts, visual plans, storyboards, prompts, and review notes in this workspace.',
		examples: [
			{
				title: 'Start a short drama',
				prompt: 'Develop my idea into a short drama for a vertical screen. Identify the audience, main conflict, characters, and episode outline, then write the first episode. Save the project and editable documents in this workspace.'
			},
			{
				title: 'Adapt source material',
				prompt: 'Analyze the attached story for a short drama adaptation. Preserve its key facts and character motivations, propose an episode outline, and write the first episode. Read the source in manageable sections and keep source references in the project.'
			},
			{
				title: 'Plan shots and prompts',
				prompt: 'Create visual references, a storyboard, and image and video prompts from this script. Keep characters, costumes, props, shot timing, and reference images consistent. Deliver editable documents in this workspace; this task only prepares the prompts.'
			},
			{
				title: 'Review a drama project',
				prompt: 'Review this drama project for story clarity, character continuity, shot timing, and agreement between the script, storyboard, and prompts. Identify concrete locations and propose revisions while preserving the original documents.'
			}
		]
	},
	{
		id: 'wechat-article-writer',
		category: 'writing',
		keywords: ['公众号', '微信', '推文', '文章', '自媒体', '科普文章', '博客', '配图', '封面', 'wechat', 'article', 'blog', 'post'],
		name: 'WeChat articles',
		icon: 'article',
		description: 'Shape a technical topic into a readable article with a distinct voice and coordinated visuals.',
		input: 'Topic, readers, reference material, and examples of the desired voice.',
		output: 'Article, title options, cover and illustration sources, and formatted HTML.',
		examples: [
			{
				title: 'Technical article',
				prompt: 'Write a WeChat article explaining how Cursor Skills fit into everyday development. Use verified sources, a concrete workflow, and clear limitations. Include three title options, a cover concept, illustrations, and a local HTML layout.'
			},
			{
				title: 'Article cover',
				prompt: 'Design a coordinated cover for this article with a 1283 by 383 combined layout for the large and small WeChat covers. Use the article title, a restrained visual style, and readable Chinese text. Include editable source files and preview images.'
			},
			{
				title: 'Explanatory illustrations',
				prompt: 'Create a comparison diagram for Prompt, Rules, and Skills, plus a four-step setup illustration for this article. Keep the colors, typography, and terminology consistent and deliver editable diagram sources and images.'
			},
			{
				title: 'Writing style',
				prompt: 'Analyze the structure, sentence rhythm, tone, and examples in these articles. Extract a reusable style guide, then use it to revise my draft while preserving the facts and original viewpoint.'
			}
		]
	},
	{
		id: 'gongwen-skill',
		category: 'writing',
		keywords: ['公文', '通知', '请示', '报告', '函', '会议纪要', '纪要', '讲话稿', '发言稿', '红头文件', '党政机关', 'official document', 'notice', 'minutes', 'speech'],
		name: 'Official documents',
		icon: 'official',
		description: 'Draft notices, requests, minutes, and speeches with clear facts and consistent official formatting.',
		input: 'Document type, audience, source material, key facts, and an optional house template.',
		output: 'Editable Word document, source draft, and a focused revision record.',
		examples: [
			{
				title: 'Meeting notice',
				prompt: 'Draft a notice for our laboratory safety meeting from the attached arrangements. State the purpose, time, location, participants, required material, and contact. Use our unit template if provided, mark missing facts for completion, and deliver an editable Word document.'
			},
			{
				title: 'Request for approval',
				prompt: 'Use these equipment specifications and quotations to draft a purchase request for the department. Explain the need, options, budget, funding source, and decision requested. Preserve every supplied amount and citation, identify missing approvals, and deliver Word and the source draft.'
			},
			{
				title: 'Meeting minutes',
				prompt: 'Turn this meeting transcript into formal minutes. Separate discussion from confirmed decisions, group items by topic, and list responsible people and deadlines only where recorded. Preserve disagreements and unresolved items. Deliver editable Word and a concise action table.'
			},
			{
				title: 'Revise an official draft',
				prompt: 'Review this official document for unclear requests, inconsistent terminology, repeated statements, and unsupported facts. Preserve the original Word template and data. Save a new revised document with a clear change record and list the facts that still need confirmation.'
			},
			{
				title: 'Opening speech',
				prompt: 'Write a five-minute opening speech for our research collaboration workshop using the attached agenda and project notes. Address the participants, explain the shared goals and concrete next steps, and retain verified names and figures. Use a formal but natural voice and deliver editable Word.'
			}
		]
	},
	{
		id: 'md-report-summary',
		category: 'writing',
		keywords: ['周报', '月报', '年终总结', '工作总结', '述职', '复盘', '汇报', '项目总结', '进展', 'okr', 'report', 'summary', 'weekly report', 'retrospective', 'status update'],
		name: 'Reports and summaries',
		icon: 'report',
		description: 'Turn notes and drafts into a focused report with clear outcomes, next steps, and open issues.',
		input: 'Notes or draft, reporting period, audience, and supporting material.',
		output: 'A complete Markdown report with preserved data, tables, and source links.',
		examples: [
			{
				title: 'Weekly report',
				prompt: 'Prepare this week\'s report from these work notes. Organize it by project with accomplishments, next steps, and blockers. Preserve the data, tables, and images, and use web search only where external context is needed.'
			},
			{
				title: 'Quarterly update',
				prompt: 'Turn these Q1 materials into a report for the team lead. Lead with the main outcomes, compare targets with actual results, and list ongoing work, risks, owners, and next milestones. Deliver Markdown.'
			},
			{
				title: 'Project retrospective',
				prompt: 'Write a retrospective from these project records. Compare the original goals with the results, identify what worked and what caused delays, and turn the lessons into specific actions with owners and dates. Keep unsupported causes marked as open questions.'
			},
			{
				title: 'Project introduction',
				prompt: 'Prepare a concise introduction to this project for a potential collaborator. Explain the problem, intended users, current capabilities, evidence, and collaboration opportunities. Use the supplied material and deliver a polished Markdown document.'
			}
		]
	}
] as const;

export type MarketSkill = (typeof MARKET_SKILLS)[number];
export type MarketCategory = MarketSkill['category'];

/** List sections in display order; skills keep catalog order inside a section. */
export const MARKET_CATEGORIES: readonly { id: MarketCategory; label: string }[] = [
	{ id: 'writing', label: 'Writing and presentations' },
	{ id: 'diagrams', label: 'Diagrams and data' },
	{ id: 'media', label: 'Video and stories' }
];

const normalize = (value: string) => value.normalize('NFKC').toLocaleLowerCase();

/**
 * Rank skills for a search query. Every space-separated term must match the
 * skill's English source text, its translation, or a keyword; name and keyword
 * matches rank above description and example matches.
 * @param query - user input; blank returns no results.
 * @param translate - current UI translation for catalog strings.
 * @returns matching skills, best match first, catalog order for ties.
 */
export function searchMarketSkills(
	query: string,
	translate: (key: string) => string
): MarketSkill[] {
	const terms = normalize(query).split(/\s+/u).filter(Boolean);
	if (terms.length === 0) return [];
	const both = (key: string) => normalize(`${key}\n${translate(key)}`);
	const scored = MARKET_SKILLS.map((skill, index) => {
		const fields: [string, number][] = [
			[both(skill.name), 8],
			[normalize(skill.keywords.join('\n')), 6],
			[[skill.description, skill.input, skill.output].map(both).join('\n'), 3],
			[skill.examples.map((example) => both(example.title)).join('\n'), 2],
			[skill.examples.map((example) => both(example.prompt)).join('\n'), 1]
		];
		let score = 0;
		for (const term of terms) {
			const best = Math.max(
				0,
				...fields.filter(([text]) => text.includes(term)).map(([, weight]) => weight)
			);
			if (best === 0) return { skill, index, score: 0 };
			score += best;
		}
		return { skill, index, score };
	});
	return scored
		.filter((item) => item.score > 0)
		.sort((left, right) => right.score - left.score || left.index - right.index)
		.map((item) => item.skill);
}

export type SkillDraftRequest = {
	enableSubagents?: boolean;
	skillId: string;
	prompt: string;
	requestId: string;
	folder: { id: string; [key: string]: unknown } | null;
};
