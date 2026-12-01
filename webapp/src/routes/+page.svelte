<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { asset } from '$app/paths';
	import { scaleSequential } from 'd3-scale';
	import { interpolateViridis } from 'd3-scale-chromatic';
	import { Points, ScatterChart, Tooltip } from 'layerchart';
	import type { Feature, FeatureCollection } from 'geojson';
	import type { GeoJSONSource, Map as MlMap, Popup as MlPopup } from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	// Vite bundles the MapLibre worker and hands back its URL (the page is ssr=false).
	import mlWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';

	type Venue = {
		name: string;
		lat: number;
		lon: number;
		family: string | null;
		specific: string | null;
		source: string;
		cuisine_source?: string;
	};

	type SampleVenue = {
		name: string;
		family: string;
		specific: string | null;
		source: string;
		cuisine_source?: string;
	};

	type Stats = {
		venuesTotal: number;
		venuesChains: number;
		venuesScored: number;
		coverage: number;
		cuisineFromFsq: number;
	};

	/** all normalised stats for one street (indexed by id in `london.json`) */
	type StreetStats = {
		/** stable identity: equals `name` when unique, else `name#N` */
		id: string;
		/** raw street name (may be shared across boroughs) */
		name: string;
		/** disambiguated display label (e.g. `High Street (N8)`) */
		label: string;
		boroughs: string[];
		n: number;
		kinds: number;
		simpson: number;
		shannon: number;
		mix: Record<string, number>;
		mix_fine: Record<string, number>;
		length_m: number;
		sample: SampleVenue[];
		/** independent-venue count — distinct from the scored `n` */
		venues: number;
	};

	type Index = {
		area: string;
		/** minimum venues for a street to be ranked */
		minN: number;
		/** minimum OSM length (m) for a street to be ranked; 0 = unknown = rankable */
		minLengthM: number;
		boroughs: { tag: string; name: string; file: string }[];
		stats: Stats;
		statsByBorough: Record<string, Stats>;
		families: string[];
		familiesFine: Record<string, string>;
		/** south, west, north, east */
		bbox: [number, number, number, number];
		/** id -> per-street stats */
		streets: Record<string, StreetStats>;
	};

	type FeatureProps = {
		id: string;
		name: string;
		label: string;
		borough: string;
		borough_tag: string;
	};
	type PolyProps = StreetStats & { borough: string; rank: number };
	type GeoFeature = Feature<{ type: 'Polygon'; coordinates: number[][][] }, FeatureProps>;

	type BoroughData = {
		tag: string;
		name: string;
		features: GeoFeature[];
		/** street id -> list of centre-lines; each line = [lon,lat][] */
		streetLines: Record<string, number[][][]>;
		/** street id -> independent venues on that street */
		venuesByStreet: Record<string, Venue[]>;
	};

	const EMPTY_STATS: Stats = {
		venuesTotal: 0,
		venuesChains: 0,
		venuesScored: 0,
		coverage: 0,
		cuisineFromFsq: 0
	};

	// --------------------------------------------------------------- async data
	let index = $state<Index | null>(null);
	/** loaded per-borough geometry, keyed by borough tag */
	let geo = $state<Record<string, BoroughData>>({});
	let loadError = $state<string | null>(null);
	const inFlight = new Set<string>();

	// UI state (declared before the loaders so `loadIndex` can seed `active`)
	// granularity: score against broad families or finest known cuisines
	let fine = $state(false);
	// which normalisation the ranking / map / detail use
	type Metric = 'raw' | 'length' | 'density';
	let metric = $state<Metric>('raw');
	let boroughTag = $state('all');
	let selected = $state<string | null>(null);
	/** enabled cuisine families; seeded once the index arrives */
	let active = $state<string[]>([]);

	async function loadBorough(tag: string) {
		if (geo[tag] || inFlight.has(tag)) return;
		const meta = index?.boroughs.find((b) => b.tag === tag);
		if (!meta) return;
		inFlight.add(tag);
		try {
			const res = await fetch(asset(`data/${meta.file}` as Parameters<typeof asset>[0]));
			if (!res.ok) throw new Error(`HTTP ${res.status}`);
			const data = (await res.json()) as BoroughData;
			geo = { ...geo, [tag]: data };
		} catch {
			loadError = `Couldn't load the map for ${meta.name}. Reload to try again.`;
		} finally {
			inFlight.delete(tag);
		}
	}

	async function loadIndex() {
		try {
			const res = await fetch(asset('data/london.json'));
			if (!res.ok) throw new Error(`HTTP ${res.status}`);
			const data = (await res.json()) as Index;
			index = data;
			active = [...data.families];
			// progressive: search/leaderboard/scatter work immediately; geometry
			// streams in behind them, one request per borough
			void Promise.all(data.boroughs.map((b) => loadBorough(b.tag)));
		} catch {
			loadError = "Couldn't load the London street data. Check your connection and reload.";
		}
	}

	// ------------------------------------------------------- index-derived views
	const families = $derived(index?.families ?? []);
	const familiesFine = $derived(index?.familiesFine ?? {});
	/** which family a fine label rolls up into (family-level labels map to themselves) */
	const famOf = (label: string) => familiesFine[label] ?? label;
	const boroughs = $derived(index?.boroughs ?? []);
	const stats = $derived(index?.stats ?? EMPTY_STATS);
	const statsByBorough = $derived(index?.statsByBorough ?? {});

	// every street entity is searchable — including those with no scored stats,
	// which still have an index entry and, once loaded, geometry
	const streetIds = $derived(Object.keys(index?.streets ?? {}));

	function boroughLabel(id: string): string {
		const idx = index;
		if (!idx) return '';
		const tags = idx.streets[id]?.boroughs ?? [];
		return tags.map((t) => idx.boroughs.find((b) => b.tag === t)?.name ?? t).join(' + ');
	}
	function venueCount(id: string): number {
		return index?.streets[id]?.venues ?? 0;
	}

	const MIN_N = $derived(index?.minN ?? 6);
	const MIN_LENGTH_M = $derived(index?.minLengthM ?? 200);
	/** rankable = enough venues and not a known-too-short street (0 = unknown) */
	function isRankable(p: PolyProps): boolean {
		return p.n >= MIN_N && !((p.length_m ?? 0) > 0 && (p.length_m ?? 0) < MIN_LENGTH_M);
	}
	const allLabel = $derived(
		boroughs.length === 5 ? 'All five boroughs' : `All ${boroughs.length} boroughs`
	);
	const area = $derived.by(() => {
		const idx = index;
		if (!idx) return '';
		if (boroughTag === 'all') return idx.area;
		return idx.boroughs.find((b) => b.tag === boroughTag)?.name ?? idx.area;
	});
	const dataStats = $derived(
		boroughTag === 'all' ? stats : (statsByBorough[boroughTag] ?? stats)
	);

	// geometry arrives per borough as centre-lines; every street is joined to the
	// index stats by id so the map can render whatever has loaded so far

	function pickBorough(tag: string) {
		if (tag === boroughTag) return;
		boroughTag = tag;
		selected = null;
	}

	// ----------------------------------------------------------------- search
	let query = $state('');
	let searchOpen = $state(false);
	let searchEl = $state<HTMLDivElement | null>(null);

	const searchResults = $derived.by(() => {
		const q = query.trim().toLowerCase();
		if (!q) return [];
		type SearchHit = { id: string; name: string; label: string };
		const starts: SearchHit[] = [];
		const contains: SearchHit[] = [];
		for (const [id, s] of Object.entries(index?.streets ?? {})) {
			const name = s.name ?? id;
			const label = s.label ?? name;
			const ln = label.toLowerCase();
			const nn = name.toLowerCase();
			const hit: SearchHit = { id, name, label };
			if (ln.startsWith(q) || nn.startsWith(q)) starts.push(hit);
			else if (ln.includes(q) || nn.includes(q)) contains.push(hit);
		}
		const cmp = (a: SearchHit, b: SearchHit) =>
			venueCount(b.id) - venueCount(a.id) || a.label.localeCompare(b.label);
		starts.sort(cmp);
		contains.sort(cmp);
		return [...starts, ...contains].slice(0, 10);
	});

	function selectStreet(id: string) {
		const tags = index?.streets[id]?.boroughs ?? [];
		// pull in the street's geometry if its borough(s) are still in flight
		for (const tag of tags) void loadBorough(tag);
		// a searched street may be hidden by the active borough filter — widen it
		// so the detail card can resolve the feature
		if (boroughTag !== 'all' && !tags.includes(boroughTag)) {
			boroughTag = tags[0] ?? 'all';
		}
		selected = id;
		query = '';
		searchOpen = false;
		setTimeout(() => {
			document.getElementById('street-map')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
		}, 80);
	}

	function onSearchKeydown(e: KeyboardEvent) {
		if (e.key === 'Enter' && searchResults.length) {
			e.preventDefault();
			selectStreet(searchResults[0].id);
		} else if (e.key === 'Escape') {
			query = '';
			searchOpen = false;
			(e.target as HTMLInputElement).blur();
		}
	}

	// ------------------------------------------------------------------ score

	function simpsonOf(counts: [string, number][]): { d: number; n: number } {
		const n = counts.reduce((s, [, v]) => s + v, 0);
		if (n < 2) return { d: 0, n };
		return { d: 1 - counts.reduce((s, [, v]) => s + (v / n) ** 2, 0), n };
	}
	function shannonOf(counts: [string, number][]): number {
		const n = counts.reduce((s, [, v]) => s + v, 0);
		if (n < 2) return 0;
		return -counts.reduce((s, [, v]) => s + (v / n) * Math.log(v / n), 0);
	}

	// --- cuisine toggles: recompute every street's index client-side (what-if lens)
	// (`active` is seeded from the index in `loadIndex`)

	// one stats entry per street id, filtered by the active borough — built from
	// the index so ranking/search/detail work before any geometry loads
	const byId = $derived.by(() => {
		const m = new Map<string, PolyProps>();
		const idx = index;
		if (!idx) return m;
		for (const [id, s] of Object.entries(idx.streets)) {
			if (boroughTag !== 'all' && !s.boroughs.includes(boroughTag)) continue;
			const name = s.name ?? id;
			const label = s.label ?? name;
			m.set(id, { ...s, id, name, label, borough: boroughLabel(id), rank: 0 });
		}
		return m;
	});
	const ranked = $derived(
		[...byId.values()]
			.filter((p) => isRankable(p) && p.mix)
			.sort((a, b) => b.simpson - a.simpson)
	);

	function countsFor(p: PolyProps): [string, number][] {
		const mix = fine ? p.mix_fine : p.mix;
		return Object.entries(mix).filter(([label]) => active.includes(famOf(label)));
	}
	function recompute(p: PolyProps): PolyProps {
		const counts = countsFor(p);
		const { d, n } = simpsonOf(counts);
		return { ...p, n, simpson: Math.max(0, d), kinds: counts.length };
	}

	// ---- length normalisation (client-side, reacts to the active lens) --------
	// OLS y = a + b*x over the active-lens streets: plain JS, no library.
	function fitOls(pts: { x: number; y: number }[]): { a: number; b: number } | null {
		const n = pts.length;
		if (n < 2) return null;
		let sx = 0, sy = 0, sxx = 0, sxy = 0;
		for (const { x, y } of pts) {
			sx += x;
			sy += y;
			sxx += x * x;
			sxy += x * y;
		}
		const denom = n * sxx - sx * sx;
		if (Math.abs(denom) < 1e-12) return null;
		const b = (n * sxy - sx * sy) / denom;
		return { a: (sy - b * sx) / n, b };
	}

	// every scored street under the active lens, before metric selection
	const lensScored = $derived(ranked.map(recompute));
	const lengthFit = $derived.by(() =>
		fitOls(
			lensScored
				.filter((p) => isRankable(p) && (p.length_m ?? 0) > 0)
				.map((p) => ({ x: Math.log(p.length_m / 1000), y: p.simpson }))
		)
	);

	/** the selected metric's value for a recomputed street (null = undefined) */
	function metricValue(p: PolyProps): number | null {
		if (metric === 'density') {
			return (p.length_m ?? 0) > 0 ? p.kinds / (p.length_m / 100) : null;
		}
		if (metric === 'length') {
			if (!lengthFit || (p.length_m ?? 0) <= 0) return null;
			const expected = lengthFit.a + lengthFit.b * Math.log(p.length_m / 1000);
			return expected > 0.05 ? p.simpson / expected : null;
		}
		return p.simpson;
	}

	/** value with the metric's unit hint (used in leaderboard / detail / chip) */
	function fmtMetric(v: number | null): string {
		const n = metricNum(v);
		if (metric === 'length') return `${n}×`;
		if (metric === 'density') return `${n}/100m`;
		return n;
	}
	function metricNum(v: number | null): string {
		if (v == null) return '—';
		return metric === 'density' ? v.toFixed(1) : v.toFixed(2);
	}
	function metricUnit(): string {
		if (metric === 'length') return '× expected for its length';
		if (metric === 'density') return 'cuisine kinds / 100 m';
		return '/ 1.00 Simpson index';
	}

	const scored = $derived.by(() =>
		lensScored.map((p) => ({ ...p, metric: metricValue(p) }))
	);
	const scoredSorted = $derived(
		[...scored]
			.filter((p) => p.metric != null)
			.sort((a, b) => (b.metric as number) - (a.metric as number))
	);

	function percentile(sorted: number[], q: number): number {
		if (!sorted.length) return 0;
		return sorted[Math.min(sorted.length - 1, Math.floor(q * (sorted.length - 1)))];
	}
	const metricDomain = $derived.by(() => {
		const vals = scoredSorted.map((p) => p.metric as number).sort((a, b) => a - b);
		if (metric === 'raw') return [0, 1];
		if (!vals.length) return [0, 1];
		const lo = vals[0];
		const hi = vals[vals.length - 1];
		const p95 = percentile(vals, 0.95);
		// clamp an extreme max so one tiny street doesn't flatten the ramp
		if (hi > 1.5 * Math.max(p95, 1e-9)) return metric === 'density' ? [0, p95] : [lo, p95];
		return metric === 'density' ? [0, hi] : [lo, hi];
	});
	const cScale = $derived(scaleSequential(interpolateViridis).domain(metricDomain));
	const rawScale = scaleSequential(interpolateViridis).domain([0, 1]);

	// one visual record per street under the active lens + metric: the city map
	// joins these to the loaded centre-lines by id
	type StreetViz = {
		id: string;
		name: string;
		label: string;
		n: number;
		kinds: number;
		length_m: number;
		metric: number | null;
		rankable: boolean;
		color: string;
	};
	const streetViz = $derived.by(() => {
		const m = new Map<string, StreetViz>();
		for (const s of byId.values()) {
			const p = recompute(s);
			const metric = metricValue(p);
			const rankable = isRankable(p);
			m.set(p.id, {
				id: p.id,
				name: p.name,
				label: p.label ?? p.name,
				n: p.n,
				kinds: p.kinds,
				length_m: p.length_m ?? 0,
				metric,
				rankable,
				color: rankable && metric != null ? cScale(metric) : '#242c3d'
			});
		}
		return m;
	});
	const UNKNOWN_VIZ = (id: string, name: string, label: string): StreetViz => ({
		id,
		name,
		label,
		n: 0,
		kinds: 0,
		length_m: 0,
		metric: null,
		rankable: false,
		color: '#242c3d'
	});

	const leaderboard = $derived(scoredSorted.slice(0, 10));
	const selectedStreet = $derived.by(() => {
		const id = selected ?? leaderboard[0]?.id;
		if (!id) return null;
		const base = byId.get(id);
		if (!base) return null;
		const p = recompute(base);
		return { ...p, metric: metricValue(p) };
	});
	const selectedStreetBase = $derived(
		selected ? byId.get(selected) : byId.get(leaderboard[0]?.id ?? '')
	);
	const selectedMetricRank = $derived.by(() => {
		if (!selectedStreet) return 0;
		const i = scoredSorted.findIndex((p) => p.id === selectedStreet.id);
		return i < 0 ? 0 : i + 1;
	});

	// ------------------------------------------------- per-street map (MapLibre)
	// Drawn from the exported line geometry + independents-only venue points.
	// Independent of the global cuisine lens: the legend/markers always count
	// every independent venue, coloured by family.

	let hiddenFamilies = $state<string[]>([]);
	let lastMapId = '';

	const mapId = $derived(selectedStreet?.id ?? null);
	/** every borough tag that contributes geometry for the selected street */
	const selectedTags = $derived.by(() => {
		const id = mapId;
		if (!id) return [] as string[];
		return index?.streets[id]?.boroughs ?? [];
	});
	// merge the street's lines/venues across every loaded borough file
	const mapVenues = $derived.by(() => {
		const id = mapId;
		const out: Venue[] = [];
		if (!id) return out;
		for (const tag of selectedTags) {
			const b = geo[tag];
			if (!b) continue;
			const vs = b.venuesByStreet[id];
			if (vs) out.push(...vs);
		}
		return out;
	});
	const mapLines = $derived.by(() => {
		const id = mapId;
		const out: number[][][] = [];
		if (!id) return out;
		for (const tag of selectedTags) {
			const b = geo[tag];
			if (!b) continue;
			const lines = b.streetLines[id];
			if (lines) out.push(...lines);
		}
		return out;
	});
	const geoLoading = $derived(selectedTags.some((tag) => !geo[tag]));
	const hasStreetGeometry = $derived(mapLines.length > 0 || mapVenues.length > 0);

	// line features for the inset
	const streetLineFC = $derived.by(
		(): FeatureCollection => ({
			type: 'FeatureCollection',
			features: mapLines.map((line) => ({
				type: 'Feature' as const,
				properties: {},
				geometry: { type: 'LineString' as const, coordinates: line }
			}))
		})
	);

	// FHRS geocodes are postcode centroids: many venues share exact coordinates.
	// Group by rounded lon/lat and fan coincident dots onto a tiny deterministic ring.
	const FAN_DEG = 8e-5;
	const streetVenueFC = $derived.by((): FeatureCollection => {
		const groups = new Map<string, Venue[]>();
		for (const v of mapVenues) {
			if (hiddenFamilies.includes(v.family ?? 'unknown')) continue;
			const key = `${v.lon.toFixed(5)}|${v.lat.toFixed(5)}`;
			const arr = groups.get(key);
			if (arr) arr.push(v);
			else groups.set(key, [v]);
		}
		const features: FeatureCollection['features'] = [];
		for (const group of groups.values()) {
			group.forEach((v, i) => {
				let lon = v.lon;
				let lat = v.lat;
				if (group.length > 1) {
					const ring = FAN_DEG * Math.min(4, group.length);
					const a = (2 * Math.PI * i) / group.length - Math.PI / 2;
					lon += Math.cos(a) * ring;
					lat += Math.sin(a) * ring;
				}
				features.push({
					type: 'Feature',
					properties: {
						name: v.name,
						family: v.family ?? 'unknown',
						specific: v.specific ?? '',
						source: v.source ?? 'FHRS',
						fsq: v.cuisine_source === 'fsq'
					},
					geometry: { type: 'Point', coordinates: [lon, lat] }
				});
			});
		}
		return { type: 'FeatureCollection', features };
	});

	const mapFamilies = $derived.by(() => {
		const counts = new Map<string, number>();
		for (const v of mapVenues) {
			const f = v.family ?? 'unknown';
			counts.set(f, (counts.get(f) ?? 0) + 1);
		}
		return [...counts.entries()]
			.sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
			.map(([f, count]) => ({ f, count }));
	});

	function toggleMapFamily(f: string) {
		hiddenFamilies = hiddenFamilies.includes(f)
			? hiddenFamilies.filter((x) => x !== f)
			: [...hiddenFamilies, f];
	}

	// reset the street-map legend dimming when the selection changes
	$effect(() => {
		const id = mapId;
		if (id !== lastMapId) {
			lastMapId = id ?? '';
			hiddenFamilies = [];
		}
	});

	// make sure the selected street's borough geometry is requested (it may not
	// have loaded yet when it is picked from search or the leaderboard)
	$effect(() => {
		const id = selectedStreet?.id;
		const idx = index;
		if (!id || !idx) return;
		const tags = idx.streets[id]?.boroughs ?? [];
		untrack(() => {
			for (const tag of tags) void loadBorough(tag);
		});
	});

	// stable per-family colours for the mix breakdown
	const FAMILY_COLORS: Record<string, string> = {
		italian: '#e4572e',
		indian_south_asian: '#f3a712',
		east_asian: '#e4569b',
		southeast_asian: '#17bebb',
		turkish_middle_eastern: '#a26ea1',
		mediterranean: '#4c9f70',
		chicken_burgers: '#c1292e',
		british_irish: '#5c80bc',
		latin_american: '#f25f5c',
		african_caribbean: '#8ac926',
		european_other: '#9d8df1',
		cafe_dessert: '#c9ada7',
		other: '#7a8290'
	};
	const famColor = (f: string) => FAMILY_COLORS[f] ?? '#7a8290';
	const famLabel = (f: string) => f.replaceAll('_', ' ');

	// -------------------------------------------------------------------- map

	// both maps lazy-load MapLibre once; the worker URL is bundled by Vite
	const MAP_STYLE = 'https://tiles.openfreemap.org/styles/dark';
	const EMPTY_FC: FeatureCollection = { type: 'FeatureCollection', features: [] };
	// zoom-scaled line widths shared by the ranked + selected centre-line layers.
	// A zoom expression must be a top-level "interpolate", so offsets are baked in.
	const DIM_WIDTH = ['interpolate', ['linear'], ['zoom'], 9, 1, 12, 1.5, 15, 2.5, 18, 4] as any;
	const RANKED_WIDTH = ['interpolate', ['linear'], ['zoom'], 9, 2.5, 12, 4, 15, 7, 18, 12] as any;
	const CASING_WIDTH = ['interpolate', ['linear'], ['zoom'], 9, 4.5, 12, 6, 15, 9, 18, 14] as any;
	const GLOW_WIDTH = ['interpolate', ['linear'], ['zoom'], 9, 8.5, 12, 10, 15, 13, 18, 18] as any;
	const SELECTED_WIDTH = ['interpolate', ['linear'], ['zoom'], 9, 3, 15, 4] as any;

	let ml: typeof import('maplibre-gl') | null = null;
	async function loadMl() {
		if (!ml) {
			const mod = await import('maplibre-gl');
			mod.setWorkerUrl(mlWorkerUrl);
			ml = mod;
		}
		return ml;
	}

	// hide business/POI symbol layers from the basemap (we draw our own streets)
	function hidePoiLayers(map: MlMap) {
		for (const layer of map.getStyle()?.layers ?? []) {
			if (layer.type === 'symbol' && layer.id.toLowerCase().includes('poi')) {
				map.setLayoutProperty(layer.id, 'visibility', 'none');
			}
		}
	}

	function tipEl(title: string, sub: string, src?: string): HTMLDivElement {
		const el = document.createElement('div');
		el.className = 'ml-tip';
		const strong = document.createElement('strong');
		strong.textContent = title;
		const span = document.createElement('span');
		span.textContent = sub;
		el.append(strong, span);
		if (src) {
			const source = document.createElement('span');
			source.className = 'ml-tip-src';
			source.textContent = src;
			el.append(source);
		}
		return el;
	}

	function cityTipSummary(p: PolyProps & { metric: number | null }): string {
		if (isRankable(p) && p.metric != null) {
			return `${fmtMetric(p.metric)} · ${p.n} venues · ${p.kinds} kinds`;
		}
		if (p.n >= MIN_N && (p.length_m ?? 0) > 0 && (p.length_m ?? 0) < MIN_LENGTH_M) {
			return `${Math.round(p.length_m)} m — too short to rank`;
		}
		if (p.n >= MIN_N) return '(length unknown)';
		return `only ${p.n} venues — below the ${MIN_N}-venue threshold`;
	}

	// every loaded centre-line, joined to the active lens/metric colours by id.
	// The whole city is drawn as lines (not buffered ribbons) over the basemap.
	const mapLineFC = $derived.by(() => {
		type LineFeature = Feature<{ type: 'LineString'; coordinates: number[][] }, StreetViz>;
		const feats: LineFeature[] = [];
		for (const b of Object.values(geo)) {
			if (boroughTag !== 'all' && b.tag !== boroughTag) continue;
			for (const [id, lines] of Object.entries(b.streetLines)) {
				const entry = index?.streets[id];
				const name = entry?.name ?? id;
				const label = entry?.label ?? name;
				const v = streetViz.get(id) ?? UNKNOWN_VIZ(id, name, label);
				for (const line of lines) {
					if (line.length < 2) continue;
					feats.push({
						type: 'Feature',
						geometry: { type: 'LineString', coordinates: line },
						properties: v
					});
				}
			}
		}
		return { type: 'FeatureCollection' as const, features: feats };
	});

	onMount(() => {
		const onDocClick = (e: MouseEvent) => {
			if (searchEl && !searchEl.contains(e.target as Node)) searchOpen = false;
		};
		document.addEventListener('click', onDocClick);
		void loadIndex();
		return () => document.removeEventListener('click', onDocClick);
	});

	// yellow centre-line overlay for the selected street (empty when none picked)
	const selectedLineFC = $derived.by((): FeatureCollection => {
		if (!selected) return EMPTY_FC;
		return {
			type: 'FeatureCollection',
			features: mapLines.map((line) => ({
				type: 'Feature' as const,
				properties: {},
				geometry: { type: 'LineString' as const, coordinates: line }
			}))
		};
	});

	// ---- full-city map -------------------------------------------------------
	let cityMapEl = $state<HTMLDivElement | null>(null);
	let cityMapReady = $state(false);
	let cityMap: MlMap | null = null;
	let cityPopup: MlPopup | null = null;

	$effect(() => {
		const el = cityMapEl;
		const idx = index;
		if (!el || !idx || cityMap) return;
		let cancelled = false;
		void (async () => {
			const lib = await loadMl();
			if (cancelled || !cityMapEl) return;
			const [south, west, north, east] = idx.bbox;
			const map = new lib.Map({
				container: el,
				style: MAP_STYLE,
				bounds: [
					[west, south],
					[east, north]
				],
				fitBoundsOptions: { padding: 16 },
				maxZoom: 18,
				attributionControl: { compact: true }
			});
			cityMap = map;
			const popup = new lib.Popup({ closeButton: false, closeOnClick: false, offset: 8 });
			cityPopup = popup;

			map.on('load', () => {
				if (cancelled) return;
				hidePoiLayers(map);

				map.addSource('streets', { type: 'geojson', data: mapLineFC });
				// non-rankable streets sit underneath as faint centre-lines
				map.addLayer({
					id: 'streets-dim',
					type: 'line',
					source: 'streets',
					filter: ['!', ['get', 'rankable']],
					layout: { 'line-cap': 'round', 'line-join': 'round' },
					paint: {
						'line-color': ['get', 'color'] as any,
						'line-width': DIM_WIDTH,
						'line-opacity': 0.28
					}
				});
				// ranked streets: dark casing + coloured core drawn above the dim lines
				map.addLayer({
					id: 'streets-casing',
					type: 'line',
					source: 'streets',
					filter: ['get', 'rankable'],
					layout: { 'line-cap': 'round', 'line-join': 'round' },
					paint: {
						'line-color': '#0b0e14',
						'line-width': CASING_WIDTH,
						'line-opacity': 0.7
					}
				});
				map.addLayer({
					id: 'streets-ranked',
					type: 'line',
					source: 'streets',
					filter: ['get', 'rankable'],
					layout: { 'line-cap': 'round', 'line-join': 'round' },
					paint: {
						'line-color': ['get', 'color'] as any,
						'line-width': RANKED_WIDTH,
						'line-opacity': 0.95
					}
				});

				map.addSource('selected', { type: 'geojson', data: selectedLineFC });
				map.addLayer({
					id: 'selected-glow',
					type: 'line',
					source: 'selected',
					layout: { 'line-cap': 'round', 'line-join': 'round' },
					paint: {
						'line-color': '#ffd166',
						'line-width': GLOW_WIDTH,
						'line-blur': 4,
						'line-opacity': 0.3
					}
				});
				map.addLayer({
					id: 'selected-line',
					type: 'line',
					source: 'selected',
					layout: { 'line-cap': 'round', 'line-join': 'round' },
					paint: {
						'line-color': '#ffd166',
						'line-width': SELECTED_WIDTH,
						'line-opacity': 1
					}
				});

				// hover + click on both the ranked and faint line layers
				for (const layerId of ['streets-ranked', 'streets-dim']) {
					map.on('mousemove', layerId, (e) => {
						const f = e.features?.[0];
						if (!f) return;
						const p = f.properties as PolyProps & { metric: number | null };
						map.getCanvas().style.cursor = 'pointer';
						popup
							.setLngLat(e.lngLat)
							.setDOMContent(tipEl(p.label ?? p.name, cityTipSummary(p)))
							.addTo(map);
					});
					map.on('mouseleave', layerId, () => {
						map.getCanvas().style.cursor = '';
						popup.remove();
					});
					map.on('click', layerId, (e) => {
						const id = e.features?.[0]?.properties?.id;
						if (id) selected = id;
					});
				}

				cityMapReady = true;
			});
		})();
		return () => {
			cancelled = true;
			cityPopup = null;
			cityMap?.remove();
			cityMap = null;
			cityMapReady = false;
		};
	});

	// stream geometry / lens / metric / selection changes into the existing map
	$effect(() => {
		const fc = mapLineFC;
		const ready = cityMapReady;
		const map = cityMap;
		if (!map || !ready) return;
		(map.getSource('streets') as GeoJSONSource | undefined)?.setData(fc);
	});
	$effect(() => {
		const fc = selectedLineFC;
		const ready = cityMapReady;
		const map = cityMap;
		if (!map || !ready) return;
		(map.getSource('selected') as GeoJSONSource | undefined)?.setData(fc);
	});

	// ---- per-street inset map ------------------------------------------------
	let streetMapEl = $state<HTMLDivElement | null>(null);
	let streetMapReady = $state(false);
	let streetMap: MlMap | null = null;
	let streetPopup: MlPopup | null = null;
	let lastStreetFit: string | null = null;

	// family colour match expression for the venue circles
	const familyColorExpr = [
		'match',
		['get', 'family'],
		...Object.entries(FAMILY_COLORS).flatMap(([k, color]) => [k, color]),
		'#7a8290'
	] as any;

	function boundsOfStreet(): [[number, number], [number, number]] | null {
		let minLon = Infinity;
		let minLat = Infinity;
		let maxLon = -Infinity;
		let maxLat = -Infinity;
		const add = (lon: number, lat: number) => {
			if (lon < minLon) minLon = lon;
			if (lat < minLat) minLat = lat;
			if (lon > maxLon) maxLon = lon;
			if (lat > maxLat) maxLat = lat;
		};
		for (const line of mapLines) for (const [lon, lat] of line) add(lon, lat);
		for (const v of mapVenues) add(v.lon, v.lat);
		if (!Number.isFinite(minLon)) return null;
		// floor the span so a very short street / single point doesn't over-zoom
		const MIN_SPAN = 0.0025; // ~275 m
		const padLon = Math.max(0, (MIN_SPAN - (maxLon - minLon)) / 2);
		const padLat = Math.max(0, (MIN_SPAN - (maxLat - minLat)) / 2);
		return [
			[minLon - padLon, minLat - padLat],
			[maxLon + padLon, maxLat + padLat]
		];
	}

	$effect(() => {
		const el = streetMapEl;
		if (!el || streetMap) return;
		let cancelled = false;
		void (async () => {
			const lib = await loadMl();
			if (cancelled || !streetMapEl) return;
			const map = new lib.Map({
				container: el,
				style: MAP_STYLE,
				center: [0, 0],
				zoom: 10,
				maxZoom: 17,
				scrollZoom: false,
				dragRotate: false,
				pitchWithRotate: false,
				touchPitch: false,
				attributionControl: false
			});
			streetMap = map;
			const popup = new lib.Popup({ closeButton: false, closeOnClick: false, offset: 8 });
			streetPopup = popup;

			map.on('load', () => {
				if (cancelled) return;
				hidePoiLayers(map);
				map.touchZoomRotate.disableRotation();

				map.addSource('street-line', { type: 'geojson', data: streetLineFC });
				map.addLayer({
					id: 'street-line-casing',
					type: 'line',
					source: 'street-line',
					layout: { 'line-cap': 'round', 'line-join': 'round' },
					paint: { 'line-color': '#0b0e14', 'line-width': 6 }
				});
				map.addLayer({
					id: 'street-line',
					type: 'line',
					source: 'street-line',
					layout: { 'line-cap': 'round', 'line-join': 'round' },
					paint: { 'line-color': '#fde725', 'line-width': 2.5 }
				});

				map.addSource('street-venues', { type: 'geojson', data: streetVenueFC });
				map.addLayer({
					id: 'street-venues',
					type: 'circle',
					source: 'street-venues',
					paint: {
						'circle-color': familyColorExpr,
						'circle-radius': 4,
						'circle-stroke-color': '#0b0e14',
						'circle-stroke-width': 0.9
					}
				});

				map.on('mousemove', 'street-venues', (e) => {
					const p = e.features?.[0]?.properties;
					if (!p) return;
					map.getCanvas().style.cursor = 'pointer';
					const src = `${String(p.source || 'FHRS').toUpperCase()}${p.fsq ? ' · FSQ cuisine' : ''}`;
					popup
						.setLngLat(e.lngLat)
						.setDOMContent(
							tipEl(String(p.name), String(p.specific || p.family || 'cuisine unknown'), src)
						)
						.addTo(map);
				});
				map.on('mouseleave', 'street-venues', () => {
					map.getCanvas().style.cursor = '';
					popup.remove();
				});

				streetMapReady = true;
				const b = boundsOfStreet();
				if (b) {
					map.fitBounds(b, { padding: 32, maxZoom: 17, duration: 0 });
					lastStreetFit = mapId;
				}
			});
		})();
		return () => {
			cancelled = true;
			streetPopup = null;
			streetMap?.remove();
			streetMap = null;
			streetMapReady = false;
			lastStreetFit = null;
		};
	});

	// update the inset data + refit when the selection changes
	$effect(() => {
		const ready = streetMapReady;
		const map = streetMap;
		const lines = streetLineFC;
		const venues = streetVenueFC;
		if (!map || !ready) return;
		(map.getSource('street-line') as GeoJSONSource | undefined)?.setData(lines);
		(map.getSource('street-venues') as GeoJSONSource | undefined)?.setData(venues);

		const id = mapId;
		const b = boundsOfStreet();
		if (b && id && lastStreetFit !== id) {
			map.fitBounds(b, { padding: 32, maxZoom: 17, duration: 0 });
			lastStreetFit = id;
		}
	});

	const areaMedian = $derived.by(() => {
		const ds = scoredSorted.map((p) => p.metric as number).sort((a, b) => a - b);
		return ds.length ? ds[Math.floor(ds.length / 2)] : 0;
	});

	// ------------------------------------------------- scatter: size vs diversity

	// x = venue count, y = RAW Simpson under the active lens — deliberately kept
	// raw so points stay comparable across the metric toggle; small first so
	// big streets draw on top
	const scatterPts = $derived(ranked.map(recompute).sort((a, b) => a.n - b.n));
	const scatterMaxN = $derived(Math.max(10, ...scatterPts.map((p) => p.n)));

	// --------------------------------------------------------------- explainer

	type Toy = { key: string; name: string; blurb: string; counts: Record<string, number> };
	const toys: Toy[] = [
		{
			key: 'monoculture',
			name: 'Italian Row',
			blurb: '40 venues, but 37 of them Italian',
			counts: { italian: 37, indian: 1, chinese: 1, thai: 1 }
		},
		{
			key: 'mixed',
			name: 'Mixed Lane',
			blurb: '40 venues, split evenly across six cuisines',
			counts: { italian: 7, indian: 7, chinese: 7, thai: 6, mexican: 7, lebanese: 6 }
		}
	];
	let toyKey = $state('monoculture');
	const toy = $derived(toys.find((t) => t.key === toyKey) as Toy);
	const toyTrials = $state<Record<string, { trials: number; diff: number }>>({});
	const toyStats = $derived(toyTrials[toyKey] ?? { trials: 0, diff: 0 });
	const toySimpson = $derived(simpsonOf(Object.entries(toy.counts)).d);

	const toyMenu = $derived.by(() => {
		const menu: string[] = [];
		for (const [k, v] of Object.entries(toy.counts)) for (let i = 0; i < v; i++) menu.push(k);
		return menu;
	});
	function samplePair() {
		const pick = () => toyMenu[Math.floor(Math.random() * toyMenu.length)];
		const a = pick();
		const b = pick();
		const t = (toyTrials[toyKey] ??= { trials: 0, diff: 0 });
		t.trials += 1;
		if (a !== b) t.diff += 1;
	}
	let lastPair = $state<{ a: string; b: string; same: boolean } | null>(null);
	function drawPair() {
		const pick = () => toyMenu[Math.floor(Math.random() * toyMenu.length)];
		const a = pick();
		const b = pick();
		const t = (toyTrials[toyKey] ??= { trials: 0, diff: 0 });
		t.trials += 1;
		const same = a === b;
		if (!same) t.diff += 1;
		lastPair = { a, b, same };
	}
	const WORDS = ['one kind of place', 'very mixed'];

	const fmtPct = (v: number) => `${Math.round(v * 100)}%`;
</script>

<svelte:head>
	<title>diverse-streets — which London street has the most diverse food scene?</title>
	<meta
		name="description"
		content="Measuring cuisine diversity on London streets with the Simpson index. Five boroughs (Camden, Hackney, Haringey, Islington, Tower Hamlets). Data: FSA FHRS open data, OpenStreetMap and Foursquare OS Places."
	/>
	<meta name="viewport" content="width=device-width, initial-scale=1" />
</svelte:head>

<div class="page">
	{#if !index}
		<section class="card" aria-live="polite">
			<p class="kicker">a diverse-streets study</p>
			<h1>Which street has the most <em>diverse</em> food scene?</h1>
			{#if loadError}
				<p class="note">{loadError}</p>
			{:else}
				<p class="hint">Loading the London street index…</p>
			{/if}
		</section>
	{:else}
		{#if loadError}
			<section class="card" aria-live="polite"><p class="note">{loadError}</p></section>
		{/if}
	<!-- ============================== hero -->
	<header class="hero">
		<p class="kicker">a diverse-streets study · {area}</p>
		<h1>Which street has the most <em>diverse</em> food scene?</h1>
		<p class="lede">
			Not the most restaurants — the most <strong>varied</strong>. We scored every
			street with the <strong>Simpson diversity index</strong>: the chance that two
			venues picked at random serve different cuisines.
		</p>
		<div class="hero-chips">
			<span class="chip big">{ranked.length} streets scored</span>
			<span class="chip big">{ranked.reduce((s, p) => s + p.n, 0)} venues</span>
			<span class="chip big">best: {leaderboard[0]?.label ?? leaderboard[0]?.name ?? '—'} ({fmtMetric(leaderboard[0]?.metric ?? null)})</span>
		</div>
		<div class="borough-picker" role="group" aria-label="borough">
			<button class="chip" class:sel={boroughTag === 'all'} onclick={() => pickBorough('all')}>
				{allLabel}
			</button>
			{#each boroughs as b (b.tag)}
				<button class="chip" class:sel={boroughTag === b.tag} onclick={() => pickBorough(b.tag)}>
					{b.name}
				</button>
			{/each}
		</div>
	</header>

	<!-- ============================== search -->
	<section class="card search-card" aria-labelledby="search-title">
		<h2 id="search-title">Find a street</h2>
		<p class="hint" style="margin: 0 0 12px">
			Search any of the {streetIds.length.toLocaleString()} named streets in the five boroughs
			— scored or not.
		</p>
		<div class="search-box" bind:this={searchEl}>
			<input
				id="street-search"
				name="street-search"
				type="search"
				value={query}
				oninput={(e) => {
					query = (e.target as HTMLInputElement).value;
					searchOpen = true;
				}}
				onkeydown={onSearchKeydown}
				onfocus={() => {
					if (query.trim()) searchOpen = true;
				}}
				placeholder="Search any street in the five boroughs…"
				aria-label="Search for a street by name"
				autocomplete="off"
				spellcheck="false"
			/>
			{#if searchOpen && query.trim()}
				<ul class="search-results">
					{#each searchResults as r (r.id)}
						<li>
							<button class="search-result" onclick={() => selectStreet(r.id)}>
								<span class="sr-name">{r.label ?? r.name}</span>
								<span class="sr-borough">{boroughLabel(r.id)}</span>
								<span class="sr-count">{venueCount(r.id)} venue{venueCount(r.id) === 1 ? '' : 's'}</span>
							</button>
						</li>
					{/each}
					{#if searchResults.length === 0}
						<li class="sr-empty">No street matches “{query}”.</li>
					{/if}
				</ul>
			{/if}
		</div>
	</section>

	<!-- ============================== explainer -->
	<section class="card" aria-labelledby="why-title">
		<h2 id="why-title">Why not just count restaurants?</h2>
		<p>
			Two streets can each have 40 venues and feel nothing alike. Counting can't tell
			them apart — diversity can. Pick a street and draw random pairs; the share of
			pairs that come back <em>different</em> converges to its Simpson index — the same
			number the map shows.
		</p>
		<div class="toy-picker" role="tablist" aria-label="example streets">
			{#each toys as t (t.key)}
				<button
					class="chip"
					class:sel={toyKey === t.key}
					onclick={() => (toyKey = t.key)}
					aria-pressed={toyKey === t.key}
				>
					<strong>{t.name}</strong> — {t.blurb}
				</button>
			{/each}
		</div>

		<div class="toy-grid">
			<div class="toy-dots" aria-hidden="true">
				{#each Object.entries(toy.counts) as [fam, count] (fam)}
					{#each Array(count) as _, i (i)}
						<span class="dot" style="background: {famColor(fam)}" title={famLabel(fam)}></span>
					{/each}
				{/each}
			</div>
			<div class="toy-play">
				<button class="primary" onclick={() => drawPair()}>
					Sample two random venues
				</button>
				{#if lastPair}
					<div class="pair" class:same={lastPair.same}>
						<span class="pair-chip" style="background: {famColor(lastPair.a)}">{famLabel(lastPair.a)}</span>
						<span class="pair-vs">{lastPair.same ? 'same' : 'different!'}</span>
						<span class="pair-chip" style="background: {famColor(lastPair.b)}">{famLabel(lastPair.b)}</span>
					</div>
				{/if}
				<p class="toy-tally">
					{#if toyStats.trials === 0}
						Draw a pair to start sampling…
					{:else}
						<strong>{toyStats.diff} of {toyStats.trials}</strong> pairs were different
						({fmtPct(toyStats.diff / toyStats.trials)}) — the street's true index is
						<strong>{toySimpson.toFixed(2)}</strong>
					{/if}
				</p>
			</div>
		</div>
	</section>

	<!-- ============================== lenses -->
	<section class="card" aria-labelledby="lens-title">
		<h2 id="lens-title">Cuisine lenses</h2>
		<p class="hint" style="margin: 0 0 12px">
			Score against broad families or the finest cuisines we can name — and untick
			families to ask “how diverse is this street <em>without them</em>?” The map,
			leaderboard and detail card all follow.
		</p>
		<div class="gran" role="group" aria-label="cuisine granularity">
			<button class="chip" class:sel={!fine} onclick={() => (fine = false)}>broad families</button>
			<button class="chip" class:sel={fine} onclick={() => (fine = true)}>specific cuisines</button>
		</div>
		<div class="toggles">
			{#each families as f (f)}
				<button
					class="chip"
					class:off={!active.includes(f)}
					onclick={() => {
						active = active.includes(f) ? active.filter((x) => x !== f) : [...active, f];
					}}
				>
					{famLabel(f)}
				</button>
			{/each}
		</div>
		<div class="gran" role="group" aria-label="normalisation" style="margin-top: 14px">
			<button class="chip" class:sel={metric === 'raw'} onclick={() => (metric = 'raw')}>
				raw Simpson
			</button>
			<button class="chip" class:sel={metric === 'length'} onclick={() => (metric = 'length')}>
				length-adjusted
			</button>
			<button class="chip" class:sel={metric === 'density'} onclick={() => (metric = 'density')}>
				kinds / 100 m
			</button>
		</div>
		<p class="hint" style="margin: 6px 0 0">
			raw = the pairwise Simpson index; length-adjusted = score ÷ the value expected for a
			street of that length (&gt;1 = more diverse than expected); density = cuisine kinds per
			100 m. Raw Simpson is already only weakly length-dependent.
		</p>
	</section>

	<!-- ============================== map -->
	<section class="card" aria-labelledby="map-title">
		<div class="sec-head">
			<h2 id="map-title">The map</h2>
			<p class="hint">tap a street for its full breakdown{active.length < families.length ? ' · scores reflect your active cuisines' : ''}</p>
		</div>
		<div class="legend" aria-hidden="true">
			<span class="word">
				{metric === 'length' ? 'below length' : metric === 'density' ? 'few kinds' : 'one kind of place'}
			</span>
			<div
				class="ramp"
				style="background: linear-gradient(to right, #440154, #3b528b, #21918c, #5ec962, #fde725)"
			></div>
			<span class="word">
				{metric === 'length' ? 'above length' : metric === 'density' ? 'many kinds' : 'very mixed'}
			</span>
		</div>
		<div class="map" role="img" aria-label="Map of streets coloured by cuisine diversity">
			<div bind:this={cityMapEl} class="map-canvas"></div>
			{#if !cityMapReady}
				<p class="hint map-loading">rendering the map…</p>
			{/if}
		</div>
		<p class="hint">
			Dimmed streets have fewer than {MIN_N} venues or are shorter than {Math.round(MIN_LENGTH_M)} m — too small a sample or too short a street to score honestly.
		</p>
	</section>

	<!-- ============================== size vs diversity scatter -->
	<section class="card" aria-labelledby="scatter-title">
		<div class="sec-head">
			<h2 id="scatter-title">Size vs. raw diversity</h2>
			<p class="hint">every scored street · y = raw Simpson (fixed across metrics) · tap a point for its breakdown{active.length < families.length ? ' · scores reflect your active cuisines' : ''}</p>
		</div>
		<div class="scatter">
			<ScatterChart
				data={scatterPts}
				x={(d) => d.n}
				y={(d) => d.simpson}
				xDomain={[0, scatterMaxN]}
				yDomain={[0, 1]}
				padding={{ left: 36, bottom: 28, top: 14, right: 14 }}
				grid={{ x: false, y: true }}
				highlight={{ lines: false, points: true, axis: 'none' }}
				props={{
					xAxis: { format: (v) => String(Math.round(Number(v))) },
					yAxis: { format: (v) => Number(v).toFixed(1), tickMarks: false }
				}}
			>
				{#snippet marks()}
					<Points seriesKey="default" r={5}>
						{#snippet children({ points })}
							{#each points as pt (pt.data.id)}
								{@const sel = pt.data.id === selected}
								<circle
									class="scat-pt"
									cx={pt.x}
									cy={pt.y}
									r={sel ? 8 : 5}
									fill={rawScale(pt.data.simpson)}
									fill-opacity={sel ? 1 : 0.9}
									stroke={sel ? '#ffd166' : '#0b0e14'}
									stroke-width={sel ? 2 : 0.8}
									role="button"
									aria-label="{pt.data.label ?? pt.data.name}: {pt.data.n} venues, diversity {pt.data.simpson.toFixed(2)}"
									onclick={() => (selected = pt.data.id)}
								/>
							{/each}
						{/snippet}
					</Points>
				{/snippet}
				{#snippet tooltip({ context })}
					{@const tip = context?.tooltip?.data as PolyProps | undefined}
					{#if tip}
						<Tooltip.Root>
							<div class="scat-tip">
								<strong>{tip.label ?? tip.name}</strong>
								<span>{tip.simpson.toFixed(2)} · {tip.n} venues · {tip.kinds} kinds</span>
							</div>
						</Tooltip.Root>
					{/if}
				{/snippet}
			</ScatterChart>
		</div>
		<p class="hint">
			Points follow the raw-Simpson Viridis ramp (independent of the metric toggle). The right
			side of the plot is crowded and still low — more venues does <em>not</em> mean more
			variety, which is the whole point.
		</p>
	</section>

	<!-- ============================== selected street detail -->
	{#if selectedStreet}
		{@const s = selectedStreet}
		{@const counts = selectedStreetBase
			? countsFor(selectedStreetBase).sort((a, b) => b[1] - a[1])
			: []}
		{@const total = counts.reduce((x, [, v]) => x + v, 0)}
		{@const shown = counts.slice(0, fine ? 10 : 8)}
		{@const restSum = counts.slice(fine ? 10 : 8).reduce((x, [, v]) => x + v, 0)}
		{@const eff = Math.exp(shannonOf(counts))}
		{@const sumSq = 1 - s.simpson}
		{@const sample = byId.get(s.id)?.sample ?? []}
		{@const lenM = s.length_m ?? 0}
		{@const expected = lengthFit && lenM > 0
			? lengthFit.a + lengthFit.b * Math.log(lenM / 1000)
			: null}
		{@const densityK = lenM > 0 ? s.kinds / (lenM / 100) : null}
		{@const densityN = lenM > 0 ? s.n / (lenM / 100) : null}
		<section class="card detail" id="street-map" aria-labelledby="detail-title">
			<h2 id="detail-title">
				{#if isRankable(s)}<span class="rank-badge">#{selectedMetricRank || '—'}</span>{/if}
				{s.label ?? s.name}
				<span class="borough">{boroughLabel(s.id) || s.borough}</span>
			</h2>

			<!-- dedicated street map: OSM line + every independent venue -->
			<div class="street-map-card">
				<div class="street-map-head">
					<div class="sm-title-wrap">
						<span class="sm-title">{s.label ?? s.name}</span>
						<span class="sm-borough">{boroughLabel(s.id) || s.borough}</span>
					</div>
					<span class="sm-meta">
						{#if geoLoading}
							loading street map…
						{:else}
							{mapVenues.length} independent venue{mapVenues.length === 1 ? '' : 's'}
							· {s.n} scored
							{#if lenM > 0}
								· {lenM >= 1000 ? `${(lenM / 1000).toFixed(1)} km` : `${Math.round(lenM)} m`}
							{/if}
						{/if}
					</span>
				</div>

				{#if hasStreetGeometry}
					<div class="street-map-wrap">
						<div
							bind:this={streetMapEl}
							class="street-map-canvas"
							role="img"
							aria-label="Map of {s.label ?? s.name}: street line and {mapVenues.length} independent venues"
						></div>
						{#if !streetMapReady}
							<p class="hint map-loading">rendering the street map…</p>
						{/if}
					</div>
				{:else if geoLoading}
					<p class="hint">loading street map…</p>
				{:else}
					<p class="hint">No OSM line or venue points available for this street.</p>
				{/if}

				{#if mapFamilies.length}
					<div class="street-legend" role="group" aria-label="filter venues by cuisine family">
						<button
							class="chip"
							class:sel={hiddenFamilies.length === 0}
							onclick={() => (hiddenFamilies = [])}
						>
							all
						</button>
						{#each mapFamilies as item (item.f)}
							<button
								class="chip"
								class:off={hiddenFamilies.includes(item.f)}
								onclick={() => toggleMapFamily(item.f)}
								aria-pressed={!hiddenFamilies.includes(item.f)}
							>
								<span
									class="fam-dot"
									style="background: {item.f === 'unknown' ? '#7a8290' : famColor(item.f)}"
								></span>
								{item.f === 'unknown' ? 'unknown' : famLabel(item.f)} · {item.count}
							</button>
						{/each}
					</div>
				{/if}
				<p class="hint">
					Every independent venue on the street (chains excluded, matching the index). FHRS
					geocodes are postcode centroids, so coincident dots are nudged apart for display.
				</p>
			</div>

			{#if isRankable(s)}
				<div class="score-row">
					<div class="score-big">
						<span class="num">{metricNum(s.metric ?? null)}</span>
						<span class="of">{metricUnit()}</span>
					</div>
					<p class="plain">
						Pick two venues at random on {s.label ?? s.name}: about
						<strong>{fmtPct(s.simpson)}</strong> of the time they serve
						<strong>different</strong> cuisines (raw Simpson {s.simpson.toFixed(2)}).
						{#if metric === 'length' && expected != null && s.metric != null}
							A street this long would be expected to score {expected.toFixed(2)}; this scores
							<strong>{s.metric.toFixed(2)}× expected</strong> —{' '}
							{s.metric > areaMedian ? 'well above' : 'around'} the area's median ratio
							({areaMedian.toFixed(2)}×).
						{:else if metric === 'density' && s.metric != null}
							<strong>{s.metric.toFixed(1)} cuisine kinds per 100 m</strong> over {Math.round(lenM)} m
							— {s.metric > areaMedian ? 'well above' : 'around'} the area's median
							({areaMedian.toFixed(1)}/100m).
						{:else}
							That's {s.simpson > areaMedian ? 'well above' : 'around'} the area's median
							street ({areaMedian.toFixed(2)}).
						{/if}
					</p>
				</div>

				<div class="stat-grid">
					<div class="stat"><span class="v">{s.n}</span><span class="k">venues scored</span></div>
					<div class="stat"><span class="v">{s.kinds}</span><span class="k">cuisine kinds</span></div>
					<div class="stat"><span class="v">{eff.toFixed(1)}</span><span class="k">effective kinds*</span></div>
					<div class="stat"><span class="v">#{selectedMetricRank || '—'}</span><span class="k">rank in area</span></div>
					<div class="stat">
						<span class="v">{lenM >= 1000 ? `${(lenM / 1000).toFixed(1)}km` : `${Math.round(lenM)}m`}</span>
						<span class="k">street length</span>
					</div>
					<div class="stat">
						<span class="v">{densityK == null ? '—' : densityK.toFixed(1)}</span>
						<span class="k">kinds / 100 m</span>
					</div>
					<div class="stat">
						<span class="v">{densityN == null ? '—' : densityN.toFixed(1)}</span>
						<span class="k">venues / 100 m</span>
					</div>
				</div>

				<h3>The mix</h3>
				<div class="bars">
					{#each shown as [label, cnt] (label)}
						{@const pct = cnt / Math.max(total, 1)}
						<div class="bar-row">
							<span class="bar-label">{famLabel(label)}</span>
							<div class="bar-track">
								<div class="bar" style="width: {pct * 100}%; background: {famColor(famOf(label))}"></div>
							</div>
							<span class="bar-val">{cnt}</span>
						</div>
					{/each}
					{#if restSum > 0}
						<div class="bar-row">
							<span class="bar-label">other kinds</span>
							<div class="bar-track">
								<div class="bar" style="width: {(restSum / Math.max(total, 1)) * 100}%; background: #7a8290"></div>
							</div>
							<span class="bar-val">{restSum}</span>
						</div>
					{/if}
				</div>

				<h3>A taste of the street</h3>
				<p class="hint" style="margin: 0 0 8px">
					{sample.length} of {s.n} venues, picked to show the range
				</p>
				<ul class="venues">
					{#each sample as v, i (`${v.name}#${i}`)}
						<li>
							<span class="dot" style="background: {famColor(v.family)}"></span>
							<span class="vname">{v.name}</span>
							<span class="vfam">{famLabel(v.specific || v.family)}</span>
							{#if v.cuisine_source === 'fsq'}
								<span class="vsrc" title="Cuisine inferred from Foursquare OS Places">FSQ</span>
							{/if}
						</li>
					{/each}
				</ul>

				<details class="math">
					<summary>where the number comes from</summary>
					<p>
						<code>D = 1 − Σ (share)²</code> — for {s.label ?? s.name}, the squared shares sum to
						<strong>{sumSq.toFixed(3)}</strong>, so D = 1 − {sumSq.toFixed(3)} = <strong>{s.simpson.toFixed(3)}</strong>.
						Squaring is what makes one dominant cuisine weigh so heavily.
					</p>
					<p class="footnote">* effective kinds = e<sup>Shannon</sup>: how many
						equal-sized cuisines would give the same diversity ({s.shannon.toFixed(2)}).</p>
				</details>
			{:else}
				<p class="note">
					{#if s.n >= MIN_N}
						At {Math.round(lenM)} m this street is shorter than {Math.round(MIN_LENGTH_M)} m — too small to be a real street, so it isn't ranked.
					{:else}
						Only {s.n} scored venue{s.n === 1 ? '' : 's'} — below the {MIN_N}-venue threshold,
						so this street isn't ranked.
					{/if}
					The map above still shows every independent venue.
				</p>
				{#if s.n >= 2}
					<div class="score-row">
						<div class="score-big">
							<span class="num">{s.simpson.toFixed(2)}</span>
							<span class="of">raw Simpson (unranked)</span>
						</div>
						<p class="plain">
							Pick two venues at random on {s.label ?? s.name}: about
							<strong>{fmtPct(s.simpson)}</strong> of the time they serve
							<strong>different</strong> cuisines — but
							{#if s.n >= MIN_N}
								the street is too short for a fair comparison.
							{:else}
								with only {s.n} scored venues this isn't a reliable ranking.
							{/if}
						</p>
					</div>
				{/if}
			{/if}
		</section>
	{/if}

	<!-- ============================== leaderboard -->
	<section class="card" aria-labelledby="board-title">
		<h2 id="board-title">
			{metric === 'length'
				? 'Most diverse for their length'
				: metric === 'density'
					? 'Most cuisine kinds per 100 m'
					: 'Most diverse streets'}
		</h2>
		<ol class="board">
			{#each leaderboard as p (p.id)}
				{@const mv = p.metric ?? 0}
				{@const barPct = metricDomain[1] > metricDomain[0]
					? Math.max(0, Math.min(100, ((mv - metricDomain[0]) / (metricDomain[1] - metricDomain[0])) * 100))
					: mv * 100}
				<li>
					<button class="row" class:sel={selected === p.id} onclick={() => { selected = p.id; document.getElementById('detail-title')?.scrollIntoView({ behavior: 'smooth' }); }}>
						<span class="rank">{leaderboard.indexOf(p) + 1}</span>
						<span class="name">{p.label ?? p.name}</span>
						<span class="borough">{boroughLabel(p.id) || p.borough}</span>
						<span class="mini-track"><span class="mini-bar" style="width: {barPct}%; background: {cScale(mv)}"></span></span>
						<span class="d">{fmtMetric(p.metric)}</span>
					</button>
				</li>
			{/each}
		</ol>
	</section>

	<!-- ============================== method -->
	<section class="card method">
		<h2>How this was measured</h2>
		<ul>
			<li><strong>Venues</strong> come from the Food Standards Agency's FHRS open data (hygiene-rated food businesses), enriched with OpenStreetMap cuisine tags and Foursquare OS Places categories where venues match.</li>
			<li><strong>Cuisines</strong> are grouped into {families.length} broad families; streets need at least {MIN_N} venues and a length of at least {Math.round(MIN_LENGTH_M)} m to be scored.</li>
			<li><strong>Independents only:</strong> {dataStats.venuesChains} chain venues (Pret, Costa, McDonald's, Greggs…) are excluded — we're scoring independent food scenes. A venue counts as a chain if its brand is a known UK multi-site name, or the same name appears 3+ times in the area.</li>
			<li><strong>Coverage:</strong> {Math.round(dataStats.coverage * 100)}% of {dataStats.venuesTotal} independent venues in {area} could be assigned a cuisine ({dataStats.venuesScored} scored); {dataStats.cuisineFromFsq} of those cuisines were filled from Foursquare OS Places.</li>
			<li><strong>Strengths of the index:</strong> it captures variety <em>and</em> balance — a street of 37 Italians + 3 others scores 0.14, an even six-way mix scores 0.83.</li>
			<li><strong>Length normalisation:</strong> street lengths are OSM way lengths inside the five boroughs (boundary-truncated, with cross-borough streets aggregated by name). The Simpson index is a pairwise probability, so it is only weakly length-dependent: over rankable streets with a known length (and at least {MIN_N} venues), corr(Simpson, log length) ≈ 0.27, corr(cuisine kinds, log length) ≈ 0.48 and corr(kinds, log n) ≈ 0.89. The real length/sampling effect is on <em>richness</em>, which is why we also show a length-adjusted Simpson (score ÷ the OLS-expected score for that length) and a per-100 m richness density.</li>
		</ul>
		<p class="footnote">
			Data: © Food Standards Agency (OGL) · © OpenStreetMap contributors (ODbL) · © Foursquare (Apache 2.0).
			Full methodology in the project's <code>openwiki/</code> knowledge bundle.
		</p>
	</section>
	{/if}

	<!-- ============================== data, licences & privacy -->
	<section class="card licences" aria-labelledby="licences-title">
		<h2 id="licences-title">Data, licences &amp; privacy</h2>
		<ul>
			<li>
				Map data © OpenStreetMap contributors, available under the
				<a href="https://opendatacommons.org/licenses/odbl/1-0/" target="_blank" rel="noopener noreferrer">Open Database License (ODbL)</a>.
				See <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">openstreetmap.org/copyright</a>.
			</li>
			<li>
				Contains public sector information licensed under the
				<a href="https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/" target="_blank" rel="noopener noreferrer">Open Government Licence v3.0</a>.
				Food hygiene rating data © Food Standards Agency and participating local authorities.
				See <a href="https://ratings.food.gov.uk/terms-and-conditions" target="_blank" rel="noopener noreferrer">ratings.food.gov.uk terms</a>; ratings are as of each business's inspection date.
			</li>
			<li>
				Basemap:
				<a href="https://openfreemap.org/" target="_blank" rel="noopener noreferrer">OpenFreeMap</a> © OpenMapTiles Data from OpenStreetMap.
			</li>
			<li>
				Cuisine labels are <strong>inferred</strong> (from OSM tags, Foursquare OS Places and name heuristics) and chain flags are <strong>heuristic</strong>, so some may be wrong. Ratings and business details are as of retrieval.
			</li>
			<li>
				<strong>Privacy:</strong> this is a static, client-side site with no analytics, advertising or tracking cookies and no accounts. Loading the maps sends standard request information (including your IP address) to OpenFreeMap. To correct or remove a record, please open an issue on the project's repository.
			</li>
			<li>
				This is an independent project, not endorsed by or affiliated with OpenStreetMap, the Food Standards Agency, Foursquare, OpenFreeMap, OpenMapTiles, any council, or any business listed.
			</li>
		</ul>
	</section>
	</div>

<style>
	:global(html) {
		background: #0b0e14;
		/* layerchart components (incl. the portaled tooltip) resolve against these */
		color-scheme: dark;
		--color-surface-content: #aab2c5;
		--color-surface-100: #0b0e14;
		--color-surface-300: #0b0e14;
	}
	:global(body) {
		margin: 0;
		background: #0b0e14;
		color: #e8eaf0;
		font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
		line-height: 1.5;
	}
	.page {
		max-width: 1100px;
		margin: 0 auto;
		padding: 16px;
		display: grid;
		gap: 16px;
	}
	.hero {
		padding: 28px 4px 6px;
	}
	.kicker {
		text-transform: uppercase;
		letter-spacing: 0.16em;
		font-size: 0.68rem;
		color: #fde725;
		margin: 0 0 10px;
	}
	h1 {
		font-size: clamp(1.7rem, 5.5vw, 2.8rem);
		line-height: 1.12;
		margin: 0 0 12px;
		max-width: 20ch;
	}
	h1 em {
		font-style: normal;
		color: #fde725;
	}
	.lede {
		color: #aab2c5;
		max-width: 56ch;
		margin: 0 0 16px;
	}
	.hero-chips {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
	}
	.borough-picker {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin-top: 12px;
	}
	.chip {
		font: inherit;
		font-size: 0.78rem;
		padding: 6px 12px;
		border-radius: 999px;
		border: 1px solid #2c3444;
		background: #131826;
		color: #cdd4e4;
		cursor: pointer;
	}
	.chip.big {
		cursor: default;
	}
	.chip.sel {
		border-color: #fde725;
		color: #fde725;
	}
	.card {
		background: #0e121b;
		border: 1px solid #232936;
		border-radius: 16px;
		padding: 20px;
	}
	h2 {
		font-size: 1.05rem;
		margin: 0 0 10px;
	}
	.sec-head {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		justify-content: space-between;
		gap: 8px;
	}
	.hint {
		font-size: 0.78rem;
		color: #8b93a7;
		margin: 6px 0 0;
	}
	/* toy explainer */
	.toy-picker {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin: 14px 0;
	}
	.toy-picker .chip {
		line-height: 1.35;
		text-align: left;
	}
	.toy-picker .chip strong {
		color: inherit;
	}
	.toy-grid {
		display: grid;
		gap: 14px;
	}
	.toy-dots {
		display: flex;
		flex-wrap: wrap;
		gap: 5px;
		padding: 12px;
		background: #131826;
		border-radius: 12px;
	}
	.dot {
		width: 14px;
		height: 14px;
		border-radius: 50%;
		display: inline-block;
	}
	.toy-tally {
		margin: 10px 0 0;
		font-size: 0.85rem;
		color: #aab2c5;
	}
	.pair {
		display: flex;
		align-items: center;
		gap: 10px;
		margin-top: 12px;
		flex-wrap: wrap;
	}
	.pair-chip {
		color: #0b0e14;
		font-weight: 700;
		font-size: 0.8rem;
		padding: 4px 12px;
		border-radius: 999px;
	}
	.pair-vs {
		font-size: 0.85rem;
		color: #aab2c5;
		font-style: italic;
		min-width: 72px;
		text-align: center;
	}
	.pair.same .pair-vs {
		color: #f25f5c;
		font-style: normal;
		font-weight: 600;
	}
	button.primary {
		font: inherit;
		font-weight: 600;
		color: #0b0e14;
		background: #fde725;
		border: 0;
		border-radius: 10px;
		padding: 10px 16px;
		cursor: pointer;
	}
	button.primary:active {
		transform: translateY(1px);
	}
	.gran {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		margin-bottom: 10px;
	}
	.toggles {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.chip.off {
		opacity: 0.35;
		text-decoration: line-through;
	}
	/* search */
	.search-box {
		position: relative;
	}
	.search-box input {
		width: 100%;
		box-sizing: border-box;
		font: inherit;
		font-size: 0.95rem;
		color: #e8eaf0;
		background: #131826;
		border: 1px solid #2c3444;
		border-radius: 10px;
		padding: 11px 14px;
	}
	.search-box input::placeholder {
		color: #8b93a7;
	}
	.search-box input:focus {
		outline: none;
		border-color: #fde725;
	}
	.search-results {
		position: absolute;
		z-index: 20;
		top: calc(100% + 6px);
		left: 0;
		right: 0;
		margin: 0;
		padding: 4px;
		list-style: none;
		background: #151b29;
		border: 1px solid #2c3444;
		border-radius: 10px;
		box-shadow: 0 12px 28px rgba(0, 0, 0, 0.45);
		max-height: 320px;
		overflow-y: auto;
	}
	.search-result {
		display: flex;
		align-items: baseline;
		gap: 10px;
		width: 100%;
		font: inherit;
		font-size: 0.85rem;
		text-align: left;
		color: #e8eaf0;
		background: transparent;
		border: 0;
		border-radius: 8px;
		padding: 8px 10px;
		cursor: pointer;
	}
	.search-result:hover,
	.search-result:focus-visible {
		background: #1e2637;
		outline: none;
	}
	.sr-name {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.sr-borough {
		flex: none;
		color: #8b93a7;
		font-size: 0.72rem;
	}
	.sr-count {
		flex: none;
		color: #fde725;
		font-size: 0.72rem;
		font-variant-numeric: tabular-nums;
	}
	.sr-empty {
		padding: 10px;
		color: #8b93a7;
		font-size: 0.82rem;
	}
	/* per-street map */
	.street-map-card {
		margin: 12px 0 18px;
	}
	.street-map-head {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		justify-content: space-between;
		gap: 6px 12px;
		margin-bottom: 8px;
	}
	.sm-title {
		font-weight: 700;
		font-size: 0.95rem;
	}
	.sm-borough {
		margin-left: 8px;
		font-size: 0.72rem;
		color: #8b93a7;
	}
	.sm-meta {
		font-size: 0.75rem;
		color: #aab2c5;
		font-variant-numeric: tabular-nums;
	}
	.street-map-wrap {
		position: relative;
		border-radius: 12px;
		overflow: hidden;
		background: #0d1119;
	}
	.street-map-canvas {
		width: 100%;
		aspect-ratio: 800 / 420;
		background: #0d1119;
		touch-action: manipulation;
	}
	.street-legend {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		margin-top: 10px;
	}
	.fam-dot {
		display: inline-block;
		width: 9px;
		height: 9px;
		border-radius: 50%;
		margin-right: 5px;
		vertical-align: middle;
	}
	.note {
		margin: 14px 0 0;
		padding: 10px 12px;
		border-radius: 10px;
		background: #1a2030;
		border: 1px solid #2c3444;
		color: #cdd4e4;
		font-size: 0.85rem;
	}
	/* map */
	.legend {
		display: flex;
		align-items: center;
		gap: 10px;
		margin-bottom: 8px;
	}
	.ramp {
		flex: 1;
		height: 10px;
		border-radius: 5px;
		max-width: 380px;
	}
	.word {
		font-size: 0.72rem;
		color: #8b93a7;
		font-style: italic;
	}
	.map {
		position: relative;
		min-height: 380px;
		height: 62vh;
		max-height: 640px;
		border-radius: 12px;
		background: #0d1119;
		overflow: hidden;
		cursor: pointer;
	}
	.map-canvas {
		position: absolute;
		inset: 0;
	}
	.map-loading {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		margin: 0;
		padding: 16px;
		pointer-events: none;
	}
	/* MapLibre popups are outside Svelte's scoping, so style them globally */
	:global(.maplibregl-popup-content) {
		background: #1a2030;
		border: 1px solid #2c3444;
		border-radius: 9px;
		padding: 7px 10px;
		box-shadow: 0 8px 20px rgba(0, 0, 0, 0.4);
		color: #aab2c5;
	}
	:global(.maplibregl-popup-tip) {
		display: none;
	}
	:global(.ml-tip) {
		display: grid;
		gap: 2px;
		max-width: 220px;
		font-size: 0.78rem;
		color: #aab2c5;
		white-space: nowrap;
	}
	:global(.ml-tip strong) {
		color: #e8eaf0;
	}
	:global(.ml-tip-src) {
		font-size: 0.64rem;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: #7dd3fc;
	}
	/* scatter */
	.scatter {
		height: 340px;
		/* layerchart axis/tooltip vars, dark-themed to match the page */
		--color-surface-content: #aab2c5;
		--color-surface-100: #0b0e14;
		--color-surface-300: #0b0e14;
		color: #aab2c5;
	}
	.scat-pt {
		cursor: pointer;
		transition: r 120ms, stroke-width 120ms;
	}
	.scat-pt:hover {
		r: 7;
	}
	.scat-tip {
		display: grid;
		gap: 2px;
	}
	.scat-tip strong {
		color: #e8eaf0;
	}
	.scat-tip span {
		color: #aab2c5;
		font-size: 0.75rem;
	}
	/* detail */
	.rank-badge {
		display: inline-grid;
		place-items: center;
		background: #fde725;
		color: #0b0e14;
		border-radius: 8px;
		font-size: 0.8rem;
		padding: 2px 8px;
		margin-right: 8px;
		vertical-align: middle;
	}
	.score-row {
		display: flex;
		gap: 20px;
		align-items: center;
		flex-wrap: wrap;
		margin: 12px 0;
	}
	.score-big .num {
		font-size: 3.4rem;
		font-weight: 800;
		color: #fde725;
		line-height: 1;
	}
	.score-big .of {
		display: block;
		font-size: 0.75rem;
		color: #8b93a7;
	}
	.plain {
		flex: 1;
		min-width: 240px;
		margin: 0;
		color: #cdd4e4;
	}
	.stat-grid {
		display: grid;
		grid-template-columns: repeat(4, 1fr);
		gap: 8px;
		margin: 10px 0 18px;
	}
	.stat {
		background: #131826;
		border-radius: 10px;
		padding: 10px;
		text-align: center;
	}
	.stat .v {
		display: block;
		font-weight: 700;
		font-size: 1.15rem;
	}
	.stat .k {
		font-size: 0.68rem;
		color: #8b93a7;
	}
	h3 {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.14em;
		color: #8b93a7;
		margin: 16px 0 8px;
	}
	.bars {
		display: grid;
		gap: 6px;
	}
	.bar-row {
		display: grid;
		grid-template-columns: minmax(110px, 170px) 1fr 34px;
		gap: 10px;
		align-items: center;
		font-size: 0.8rem;
	}
	.bar-track {
		background: #131826;
		border-radius: 4px;
		height: 14px;
		overflow: hidden;
	}
	.bar {
		height: 100%;
		border-radius: 4px;
	}
	.bar-val {
		text-align: right;
		font-variant-numeric: tabular-nums;
		color: #aab2c5;
	}
	.venues {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
		gap: 6px 14px;
	}
	.venues li {
		display: flex;
		align-items: baseline;
		gap: 8px;
		padding: 5px 8px;
		background: #131826;
		border-radius: 8px;
		font-size: 0.82rem;
	}
	.venues .dot {
		flex: none;
		width: 10px;
		height: 10px;
		border-radius: 50%;
		align-self: center;
	}
	.vname {
		flex: 1;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.vfam {
		flex: none;
		color: #8b93a7;
		font-size: 0.7rem;
		text-transform: uppercase;
		letter-spacing: 0.06em;
	}
	.vsrc {
		flex: none;
		font-size: 0.58rem;
		font-weight: 700;
		letter-spacing: 0.08em;
		color: #7dd3fc;
		border: 1px solid #1e3a4a;
		border-radius: 4px;
		padding: 1px 4px;
	}
	.math {
		margin-top: 14px;
		font-size: 0.85rem;
		color: #aab2c5;
	}
	.math summary {
		cursor: pointer;
		color: #cdd4e4;
	}
	.footnote {
		font-size: 0.75rem;
		color: #8b93a7;
	}
	/* leaderboard */
	.board {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 4px;
	}
	.row {
		display: flex;
		gap: 10px;
		align-items: center;
		width: 100%;
		padding: 8px 10px;
		background: transparent;
		border: 1px solid transparent;
		border-radius: 10px;
		color: inherit;
		font: inherit;
		cursor: pointer;
		text-align: left;
	}
	.row:hover {
		background: #151b29;
	}
	.row.sel {
		border-color: #fde725;
	}
	.rank {
		width: 20px;
		color: #8b93a7;
		font-size: 0.8rem;
	}
	.name {
		flex: none;
		width: 150px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.borough {
		flex: none;
		width: 110px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: 0.72rem;
		font-weight: 400;
		color: #8b93a7;
	}
	.detail .borough {
		margin-left: 8px;
		width: auto;
	}
	.mini-track {
		flex: 1;
		height: 8px;
		background: #131826;
		border-radius: 4px;
		overflow: hidden;
	}
	.mini-bar {
		display: block;
		height: 100%;
	}
	.d {
		width: 68px;
		text-align: right;
		font-variant-numeric: tabular-nums;
		color: #fde725;
		font-weight: 700;
		font-size: 0.82rem;
		white-space: nowrap;
	}
	.method ul {
		margin: 0;
		padding-left: 18px;
		color: #aab2c5;
		font-size: 0.88rem;
		display: grid;
		gap: 8px;
	}
	.licences ul {
		margin: 0;
		padding-left: 18px;
		color: #aab2c5;
		font-size: 0.76rem;
		display: grid;
		gap: 6px;
	}
	.licences a {
		color: #fde725;
	}
	@media (max-width: 640px) {
		.page {
			padding: 12px;
		}
		.card {
			padding: 16px;
		}
		.map {
			height: 58vh;
			min-height: 320px;
		}
		.scatter {
			height: 280px;
		}
		.stat-grid {
			grid-template-columns: repeat(2, 1fr);
		}
		.name {
			width: 110px;
		}
		.row .borough {
			display: none;
		}
		.bar-row {
			grid-template-columns: minmax(90px, 120px) 1fr 30px;
		}
	}
</style>
