import { atlasLayout, type LayoutRequest } from './graphLayout';

self.onmessage = (event: MessageEvent<LayoutRequest & { id: number }>) => {
	const { id, ...request } = event.data;
	self.postMessage({ id, points: atlasLayout(request) });
};
