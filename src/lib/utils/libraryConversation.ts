export type LibraryPassage = {
	paperId: string; filename: string; page: number; endPage: number; label: string;
	text: string; translated: boolean;
	regionId?: string; documentId?: string;
};
