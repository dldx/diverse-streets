<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { asset } from '$app/paths';
	import { cn } from '#lib/utils.js';
	import { logDiversityT, RAW_DOMAIN } from '#lib/colorScale.js';
	import { scaleSqrt } from 'd3-scale';
	import { interpolateViridis } from 'd3-scale-chromatic';
	import {
		AnnotationLine,
		AnnotationPoint,
		AnnotationRange,
		Area,
		Chart,
		Group,
		Rect,
		Svg,
		LineChart,
		Points,
		ScatterChart,
		Text,
		Tooltip
	} from 'layerchart';
	import { Treemap } from 'layerchart/hierarchy';
	import { hierarchy, type HierarchyNode, type HierarchyRectangularNode } from 'd3-hierarchy';
	import { VList, type VListHandle } from 'virtua/svelte';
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
		/** city-wide cuisine rarity (surprise in bits) per lens scale */
		rarity?: Record<RarityLevel, RarityTable>;
		/** south, west, north, east */
		bbox: [number, number, number, number];
		/** id -> per-street stats */
		streets: Record<string, StreetStats>;
		/** optional simplified all-boroughs geometry for the overview map */
		overviewFile?: string | null;
		/** optional vector-tile archive supplying the non-rankable context lines */
		pmtiles?: string | null;
	};

	type FeatureProps = {
		id: string;
		name: string;
		label: string;
		borough: string;
		borough_tag: string;
	};
	type PolyProps = StreetStats & {
		borough: string;
		rank: number;
		/** rarity-weighted effective kinds + city-wide surprise (bits), from recompute */
		rarity?: number | null;
		surprise?: number | null;
	};
	type GeoFeature = Feature<{ type: 'Polygon'; coordinates: number[][][] }, FeatureProps>;

	type BoroughData = {
		tag: string;
		name: string;
		/** legacy ribbon geometry; no longer emitted by default and unused */
		features?: GeoFeature[];
		/** street id -> list of centre-lines; each line = [lon,lat][] */
		streetLines: Record<string, number[][][]>;
		/** street id -> independent venues on that street */
		venuesByStreet: Record<string, Venue[]>;
	};

	/** small all-boroughs payload: simplified centre-lines for rankable streets */
	type OverviewData = {
		streetLines: Record<string, number[][][]>;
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
	/** simplified all-boroughs geometry, used for the "All boroughs" map */
	let overview = $state<OverviewData | null>(null);
	let loadError = $state<string | null>(null);
	const inFlight = new Set<string>();

	// UI state (declared before the loaders so `loadIndex` can seed `active`)
	// granularity: score against broad families or finest known cuisines
	let fine = $state(false);
	// which normalisation the ranking / map / detail use
	type Metric = 'raw' | 'length' | 'density' | 'rarity';
	let metric = $state<Metric>('raw');
	let boroughTag = $state('all');
	let selected = $state<string | null>(null);
	/** transient scatter-hover preview only — never the pinned selection */
	let hoveredId = $state<string | null>(null);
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

	async function loadOverview(file: string) {
		try {
			const res = await fetch(asset(`data/${file}` as Parameters<typeof asset>[0]));
			if (!res.ok) throw new Error(`HTTP ${res.status}`);
			overview = (await res.json()) as OverviewData;
		} catch {
			loadError = "Couldn't load the overview map. Reload to try again.";
		}
	}

	async function loadIndex() {
		try {
			const res = await fetch(asset('data/london.json'));
			if (!res.ok) throw new Error(`HTTP ${res.status}`);
			const data = (await res.json()) as Index;
			index = data;
			active = [...data.families];
			if (data.overviewFile) {
				// large datasets ship a compact overview; full per-borough files are
				// fetched on demand (borough pick / street selection), not on mount
				void loadOverview(data.overviewFile);
			} else {
				// progressive: search/leaderboard/scatter work immediately; geometry
				// streams in behind them, one request per borough
				void Promise.all(data.boroughs.map((b) => loadBorough(b.tag)));
			}
		} catch {
			loadError = "Couldn't load the London street data. Check your connection and reload.";
		}
	}

	// ------------------------------------------------------- index-derived views
	const families = $derived(index?.families ?? []);
	const familiesFine = $derived(index?.familiesFine ?? {});
	/** which family a fine label rolls up into (family-level labels map to themselves) */
	const famOf = (label: string) => familiesFine[label] ?? label;
	/**
	 * The web resolver's `unknown` fine label: the family is known but the
	 * cuisine evidence was inconclusive. It pools venues from several families,
	 * so it has no family of its own (`famOf` → `unknown`) and is never filtered
	 * out by the family toggles — like missing data, it still counts in `n`.
	 */
	const UNCLEAR = 'unknown';
	/** display name of a fine label (or family) */
	const fineLabel = (l: string) => (l === UNCLEAR ? 'cuisine unclear' : famLabel(l));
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
	const allLabel = $derived(`All ${boroughs.length} boroughs`);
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
		if (tag !== boroughTag) {
			boroughTag = tag;
			selected = null;
			hoveredId = null;
		}
		// With PMTiles the city map no longer needs the per-borough geometry — the
		// tiles + overview cover it; only the per-street inset still does (and that
		// is requested lazily by the selected-street effect). Fall back to the old
		// behaviour when no tile archive is present.
		if (!index?.pmtiles && tag !== 'all') void loadBorough(tag);
	}

	// ----------------------------------------------------------------- search
	let query = $state('');
	/** debounced copy of `query` that actually drives the (linear) scan */
	let debouncedQuery = $state('');
	/** roving highlight over the visible results */
	let activeIndex = $state(0);
	let searchOpen = $state(false);
	let searchEl = $state<HTMLDivElement | null>(null);
	let vlist = $state<VListHandle | null>(null);
	const SEARCH_LIMIT = 50;

	// keep typing responsive: only scan the index once the user pauses briefly
	$effect(() => {
		const q = query;
		const t = setTimeout(() => {
			debouncedQuery = q;
		}, 80);
		return () => clearTimeout(t);
	});

	// a new query starts at the top of the list
	$effect(() => {
		void debouncedQuery;
		activeIndex = 0;
	});

	const searchResults = $derived.by(() => {
		const q = debouncedQuery.trim().toLowerCase();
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
		return [...starts, ...contains].slice(0, SEARCH_LIMIT);
	});

	const activeDescendant = $derived(
		searchOpen && searchResults[activeIndex]
			? `search-opt-${activeIndex}`
			: undefined
	);

	function moveActive(delta: number) {
		const n = searchResults.length;
		if (!n) return;
		activeIndex = (activeIndex + delta + n) % n;
		vlist?.scrollToIndex(activeIndex, { align: 'nearest' });
	}

	function selectStreet(id: string) {
		const tags = index?.streets[id]?.boroughs ?? [];
		// pull in the street's geometry if its borough(s) are still in flight
		void Promise.all(tags.map(loadBorough));
		// a searched street may be hidden by the active borough filter — widen it
		// so the detail card can resolve the feature
		if (boroughTag !== 'all' && !tags.includes(boroughTag)) {
			boroughTag = tags[0] ?? 'all';
		}
		selected = id;
		query = '';
		debouncedQuery = '';
		searchOpen = false;
		activeIndex = 0;
		setTimeout(() => {
			document.getElementById('street-map')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
		}, 80);
	}

	function onSearchKeydown(e: KeyboardEvent) {
		if (!searchOpen && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
			searchOpen = true;
		}
		if (e.key === 'ArrowDown') {
			e.preventDefault();
			moveActive(1);
		} else if (e.key === 'ArrowUp') {
			e.preventDefault();
			moveActive(-1);
		} else if (e.key === 'Home' && searchResults.length) {
			e.preventDefault();
			activeIndex = 0;
			vlist?.scrollToIndex(0, { align: 'nearest' });
		} else if (e.key === 'End' && searchResults.length) {
			e.preventDefault();
			activeIndex = searchResults.length - 1;
			vlist?.scrollToIndex(activeIndex, { align: 'nearest' });
		} else if (e.key === 'Enter' && searchResults.length) {
			e.preventDefault();
			selectStreet(searchResults[Math.min(activeIndex, searchResults.length - 1)].id);
		} else if (e.key === 'Escape') {
			query = '';
			debouncedQuery = '';
			searchOpen = false;
			activeIndex = 0;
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

	/** which lens scale a rarity table covers (the two are not comparable) */
	type RarityLevel = 'fine' | 'family';
	/** `bits[c]` = city-wide surprise of cuisine c; `meanBits` = prevalence-weighted mean */
	type RarityTable = { bits: Record<string, number>; meanBits: number };
	/** rarity-weighted effective kinds (q=2 Hill number with per-cuisine weights);
	 *  a label missing from `bits` weighs 1 (bits = meanBits); n < 2 / no table → null */
	function rarityOf(counts: [string, number][], lvl: RarityTable | undefined): number | null {
		const n = counts.reduce((s, [, v]) => s + v, 0);
		if (n < 2 || !lvl) return null;
		let sum = 0;
		for (const [c, v] of counts) {
			sum += (v / n) ** 2 / ((lvl.bits[c] ?? lvl.meanBits) / lvl.meanBits);
		}
		return 1 / sum;
	}
	/** city-wide surprise (bits) of the street's cuisine draw; a label missing from
	 *  `bits` contributes 0; n < 2 / no table → null */
	function surpriseOf(counts: [string, number][], lvl: RarityTable | undefined): number | null {
		const n = counts.reduce((s, [, v]) => s + v, 0);
		if (n < 2 || !lvl) return null;
		let bits = 0;
		for (const [c, v] of counts) {
			const b = lvl.bits[c];
			if (b != null) bits += (v / n) * b;
		}
		return bits;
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
		return Object.entries(mix).filter(
			([label]) => active.includes(famOf(label)) || (fine && label === UNCLEAR)
		);
	}
	function recompute(p: PolyProps): PolyProps {
		const counts = countsFor(p);
		const { d, n } = simpsonOf(counts);
		const rarity = index?.rarity?.[fine ? 'fine' : 'family'];
		return {
			...p,
			n,
			simpson: Math.max(0, d),
			kinds: counts.length,
			rarity: rarityOf(counts, rarity),
			surprise: surpriseOf(counts, rarity)
		};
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
		if (metric === 'rarity') return p.rarity ?? null;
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
		if (metric === 'rarity') return 'rarity-weighted effective kinds';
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
	// length/density keep a linear (p95-clamped) d3 ramp; raw Simpson uses a
	// log scale on the concentration (1 - Simpson = Σp²) so the most diverse
	// streets get much more of the yellow end. Bar widths stay linear on
	// `metricDomain`; only the colour is log-scaled. `rampT` is the shared
	// position on the ramp (0–1): the map colour, the legend histogram and its
	// brush all read it, so a brushed range is exactly a range of colours.
	function rampT(v: number): number {
		if (metric === 'raw') return logDiversityT(v, RAW_DOMAIN[0], RAW_DOMAIN[1]);
		const [d0, d1] = metricDomain;
		if (!(d1 > d0)) return 0;
		const t = (v - d0) / (d1 - d0);
		return t < 0 ? 0 : t > 1 ? 1 : t;
	}
	/** inverse of `rampT` (for the legend's per-bin value labels) */
	function rampValue(t: number): number {
		if (metric === 'raw') {
			const a = Math.log(1 - RAW_DOMAIN[0]);
			const b = Math.log(1 - RAW_DOMAIN[1]);
			return 1 - Math.exp(a - t * (a - b));
		}
		const [d0, d1] = metricDomain;
		return d0 + t * (d1 - d0);
	}
	const cScale = (v: number) => interpolateViridis(rampT(v));

	// ---- map legend: histogram over the colour ramp + a brush filter ---------
	const LEGEND_BINS = 36;
	/** ramp bin of a metric value; -1 = no colour (unscored / no value) */
	function rampBin(v: number | null): number {
		if (v == null) return -1;
		return Math.min(LEGEND_BINS - 1, Math.floor(rampT(v) * LEGEND_BINS));
	}
	type LegendBin = { i: number; t0: number; t1: number; count: number; color: string };
	const legendBins = $derived.by((): LegendBin[] => {
		const bins = Array.from({ length: LEGEND_BINS }, (_, i) => ({
			i,
			t0: i / LEGEND_BINS,
			t1: (i + 1) / LEGEND_BINS,
			count: 0,
			color: interpolateViridis((i + 0.5) / LEGEND_BINS)
		}));
		for (const p of scoredSorted) bins[rampBin(p.metric)].count++;
		return bins;
	});
	const legendMaxCount = $derived(Math.max(1, ...legendBins.map((b) => b.count)));
	// √ so a bin holding one or two streets is still visible next to a crowded one
	const legendYScale = scaleSqrt();
	/** brushed ramp range (0–1, snapped to bin edges); null = no filter */
	let legendRange = $state<[number, number] | null>(null);
	/** the brush as [first bin, last bin + 1]; null = everything shown */
	const legendBinRange = $derived.by((): [number, number] | null => {
		if (!legendRange) return null;
		const lo = Math.round(legendRange[0] * LEGEND_BINS);
		const hi = Math.round(legendRange[1] * LEGEND_BINS);
		return lo <= 0 && hi >= LEGEND_BINS ? null : [lo, hi];
	});
	function inLegend(bin: number): boolean {
		const r = legendBinRange;
		return !r || (bin >= r[0] && bin < r[1]);
	}
	function setLegendBins(lo: number, hi: number) {
		lo = Math.max(0, Math.min(LEGEND_BINS - 1, Math.round(lo)));
		hi = Math.max(lo + 1, Math.min(LEGEND_BINS, Math.round(hi)));
		legendRange = lo === 0 && hi === LEGEND_BINS ? null : [lo / LEGEND_BINS, hi / LEGEND_BINS];
	}
	// snap the brush to bin edges so every bar is either in or out
	const snapBin = (v: unknown) => Math.round(Number(v) * LEGEND_BINS) / LEGEND_BINS;
	function constrainLegend<S extends { x: unknown[] }>(sel: S): S {
		const [a, b] = sel.x;
		if (a == null || b == null) return sel;
		let lo = snapBin(Math.min(Number(a), Number(b)));
		let hi = snapBin(Math.max(Number(a), Number(b)));
		if (hi - lo < 1 / LEGEND_BINS) {
			if (hi < 1) hi = lo + 1 / LEGEND_BINS;
			else lo = hi - 1 / LEGEND_BINS;
		}
		return { ...sel, x: [lo, hi] };
	}
	function onLegendBrush({ brush }: { brush: { active?: boolean; x: unknown[] } }) {
		const [a, b] = brush.x;
		if (!brush.active || a == null || b == null) {
			legendRange = null;
			return;
		}
		setLegendBins(Math.min(Number(a), Number(b)) * LEGEND_BINS, Math.max(Number(a), Number(b)) * LEGEND_BINS);
	}
	// a brushed range means "these colours": drop it when the colours move
	// (metric switch, or a non-raw domain change from the lens or borough)
	const rampKey = $derived(`${metric}:${metricDomain[0]}:${metricDomain[1]}`);
	$effect(() => {
		void rampKey;
		legendRange = null;
	});
	const legendStreets = $derived(
		legendBinRange ? scoredSorted.filter((p) => inLegend(rampBin(p.metric))) : scoredSorted
	);
	const LEGEND_METRIC_NAME: Record<Metric, string> = {
		raw: 'Simpson',
		length: 'length-adjusted',
		density: 'kinds per 100 m',
		rarity: 'rarity-weighted'
	};
	function legendBinTitle(b: LegendBin): string {
		const lo = metricNum(rampValue(b.t0));
		const hi = metricNum(rampValue(b.t1));
		const range = b.i === 0 ? `up to ${hi}` : b.i === LEGEND_BINS - 1 ? `${lo} and up` : `${lo}–${hi}`;
		return `${b.count} street${b.count === 1 ? '' : 's'} · ${LEGEND_METRIC_NAME[metric]} ${range}`;
	}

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
		/** legend ramp bin (-1 = uncoloured); the legend brush filters on it */
		bin: number;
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
				color: rankable && metric != null ? cScale(metric) : '#242c3d',
				bin: rankable ? rampBin(metric) : -1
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
		color: '#242c3d',
		bin: -1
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
	// The legend/markers always count every independent venue (the active-family
	// filter doesn't apply) but follow the lens granularity: broad families, or
	// in the specific lens every (web-verified) cuisine, shaded within its family.

	/** legend kinds hidden on the inset (family keys, or family/cuisine keys) */
	let hiddenKinds = $state<string[]>([]);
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
			if (hiddenKinds.includes(venueKind(v))) continue;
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
						color: kindColor(venueKind(v)),
						source: v.source ?? 'FHRS',
						fsq: v.cuisine_source === 'fsq'
					},
					geometry: { type: 'Point', coordinates: [lon, lat] }
				});
			});
		}
		return { type: 'FeatureCollection', features };
	});

	/**
	 * A venue's legend key: its family, or in the specific lens `family/label`
	 * where `label` is the same fine label `mix_fine` counts (the cuisine, else
	 * the family) and `family` is its `familiesFine` family — so the inset
	 * groups and counts exactly like the mix treemap. `unknown` = no cuisine.
	 */
	function venueKind(v: { family: string | null; specific?: string | null }): string {
		if (!v.family) return 'unknown';
		if (!fine) return v.family;
		const label = v.specific || v.family;
		return `${famOf(label)}/${label}`;
	}
	const kindFamily = (k: string) => k.split('/')[0];
	const kindLabel = (k: string) =>
		k === 'unknown' ? 'no cuisine data' : fineLabel(k.slice(k.indexOf('/') + 1));
	/** mix `hex` toward white (o > 0) or the page background (o < 0) */
	function shade(hex: string, o: number): string {
		const to = o > 0 ? [255, 255, 255] : [11, 14, 20];
		const a = Math.abs(o);
		return (
			'#' +
			[1, 3, 5]
				.map((i, j) => Math.round(parseInt(hex.slice(i, i + 2), 16) * (1 - a) + to[j] * a))
				.map((x) => x.toString(16).padStart(2, '0'))
				.join('')
		);
	}
	/**
	 * One colour per cuisine on the selected street, keyed `family/cuisine`: the
	 * family's biggest cuisine keeps the family colour, the rest alternate
	 * lighter / darker shades of it. Shared by the inset, its legend, the venue
	 * sample and the mix treemap so a cuisine is the same colour everywhere.
	 */
	const cuisineShades = $derived.by(() => {
		const m = new Map<string, string>();
		const counts = new Map<string, number>();
		for (const [label, c] of Object.entries(selectedStreetBase?.mix_fine ?? {})) {
			counts.set(`${famOf(label)}/${label}`, c);
		}
		const byFam = new Map<string, [string, number][]>();
		for (const [k, c] of counts) {
			const f = kindFamily(k);
			if (!byFam.has(f)) byFam.set(f, []);
			byFam.get(f)!.push([k.slice(f.length + 1), c]);
		}
		for (const [f, kids] of byFam) {
			kids.sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
			const half = Math.ceil((kids.length - 1) / 2);
			const up = half ? Math.min(0.22, 0.5 / half) : 0;
			const down = half ? Math.min(0.16, 0.36 / half) : 0;
			kids.forEach(([label], i) => {
				const o = i === 0 ? 0 : i % 2 ? Math.ceil(i / 2) * up : -Math.ceil(i / 2) * down;
				m.set(`${f}/${label}`, shade(famColor(f), o));
			});
		}
		return m;
	});
	function kindColor(k: string): string {
		if (k === 'unknown') return '#7a8290';
		return cuisineShades.get(k) ?? famColor(kindFamily(k));
	}
	/** a treemap tile's colour: its cuisine shade in the specific lens */
	function tileColor(d: { name: string; fam: string }): string {
		return fine ? kindColor(`${d.fam}/${d.name}`) : famColor(d.fam);
	}

	const mapKinds = $derived.by(() => {
		const counts = new Map<string, number>();
		for (const v of mapVenues) {
			const k = venueKind(v);
			counts.set(k, (counts.get(k) ?? 0) + 1);
		}
		// specific lens: keep each family's cuisines together, biggest family first
		const famTotal = new Map<string, number>();
		for (const [k, c] of counts) famTotal.set(kindFamily(k), (famTotal.get(kindFamily(k)) ?? 0) + c);
		return [...counts.entries()]
			.sort((a, b) => {
				if (fine) {
					const fa = kindFamily(a[0]);
					const fb = kindFamily(b[0]);
					if (fa !== fb) return famTotal.get(fb)! - famTotal.get(fa)! || fa.localeCompare(fb);
				}
				return b[1] - a[1] || a[0].localeCompare(b[0]);
			})
			.map(([k, count]) => ({ k, count, fam: kindFamily(k) }));
	});
	/** the specific-lens legend: one group per family */
	const mapKindGroups = $derived.by(() => {
		const groups: { fam: string; kinds: typeof mapKinds }[] = [];
		for (const item of mapKinds) {
			const last = groups[groups.length - 1];
			if (last && last.fam === item.fam) last.kinds.push(item);
			else groups.push({ fam: item.fam, kinds: [item] });
		}
		return groups;
	});

	function resetMapKinds() {
		if (legendClickTimer) {
			clearTimeout(legendClickTimer);
			legendClickTimer = null;
		}
		hiddenKinds = [];
	}

	function toggleMapKind(k: string) {
		hiddenKinds = hiddenKinds.includes(k)
			? hiddenKinds.filter((x) => x !== k)
			: [...hiddenKinds, k];
	}
	/** specific lens: show only one family's cuisines; again to show everything */
	function soloMapGroup(fam: string) {
		const solo = mapKinds.every((i) => (i.fam === fam) !== hiddenKinds.includes(i.k));
		hiddenKinds = solo ? [] : mapKinds.filter((i) => i.fam !== fam).map((i) => i.k);
	}
	function isGroupSolo(fam: string): boolean {
		return hiddenKinds.length > 0 && mapKinds.every((i) => (i.fam === fam) !== hiddenKinds.includes(i.k));
	}

	// The legend supports both single- and double-click on the same button: a
	// single click toggles a family, a double-click solos it. A short timer
	// debounces so the first click of a double-click doesn't also toggle; the
	// second click cancels the pending toggle and the dblclick handler solos.
	let legendClickTimer: ReturnType<typeof setTimeout> | null = null;
	function onLegendClick(f: string) {
		if (legendClickTimer) {
			clearTimeout(legendClickTimer);
			legendClickTimer = null;
			return;
		}
		legendClickTimer = setTimeout(() => {
			legendClickTimer = null;
			toggleMapKind(f);
		}, 220);
	}
	function onLegendDblClick(f: string) {
		if (legendClickTimer) {
			clearTimeout(legendClickTimer);
			legendClickTimer = null;
		}
		soloMapKind(f);
	}
	/** true when k is shown and every other kind on the street is hidden */
	function isSolo(k: string): boolean {
		return !hiddenKinds.includes(k) && mapKinds.every((i) => i.k === k || hiddenKinds.includes(i.k));
	}
	/** hide every kind except k; if k is already soloed, restore all */
	function soloMapKind(k: string) {
		hiddenKinds = isSolo(k) ? [] : mapKinds.filter((i) => i.k !== k).map((i) => i.k);
	}

	// reset the street-map legend dimming when the selection or the lens
	// granularity changes (the legend keys change with it)
	let lastMapFine = false;
	$effect(() => {
		const id = mapId;
		const f = fine;
		if (id !== lastMapId || f !== lastMapFine) {
			lastMapId = id ?? '';
			lastMapFine = f;
			mixPick = null;
			resetMapKinds();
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
			// register the PMTiles protocol once, before any source uses `pmtiles://`
			const { Protocol } = await import('pmtiles');
			const protocol = new Protocol();
			mod.addProtocol('pmtiles', protocol.tile);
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

	// Resolve hover-tooltip stats by street id. Vector-tile features only carry
	// `id`/`boroughs`/`rankable`, so we look the street up in the index and
	// recompute it under the active lens (same numbers as the GeoJSON overlay).
	function cityTipProps(id: string | undefined): (PolyProps & { metric: number | null }) | null {
		if (!id) return null;
		const s = index?.streets[id];
		if (!s) return null;
		const base: PolyProps = {
			...s,
			id: s.id ?? id,
			name: s.name ?? id,
			label: s.label ?? s.name ?? id,
			borough: boroughLabel(id),
			rank: 0
		};
		const p = recompute(base);
		return { ...p, metric: metricValue(p) };
	}

	// Borough filter for the tile context + overlay layers: keep a feature when
	// its pipe-joined `boroughs` contains the active tag. `index-of` takes the
	// needle first, then the haystack (MapLibre expression spec).
	function boroughFilter(tag: string): any {
		return [
			'!=',
			['index-of', ['concat', '|', tag, '|'], ['concat', '|', ['get', 'boroughs'], '|']],
			-1
		];
	}
	// The legend brush (`bins` = [first, last + 1]) keeps only those ramp bins
	// coloured; brushed-out ranked streets drop to the dim layer.
	function applyCityFilters(map: MlMap, tag: string, bins: [number, number] | null) {
		const b = tag === 'all' ? null : boroughFilter(tag);
		const set = (id: string, base: any) => {
			if (!map.getLayer(id)) return;
			map.setFilter(id, b ? ['all', base, b] : base);
		};
		const inBins = bins
			? ['all', ['>=', ['get', 'bin'], bins[0]], ['<', ['get', 'bin'], bins[1]]]
			: null;
		const ranked = inBins ? ['all', ['get', 'rankable'], inBins] : ['get', 'rankable'];
		const dim = inBins
			? ['any', ['!', ['get', 'rankable']], ['!', inBins]]
			: ['!', ['get', 'rankable']];
		set('streets-vec-dim', ['==', ['get', 'rankable'], 0]);
		set('streets-dim', dim);
		set('streets-casing', ranked);
		set('streets-ranked', ranked);
	}

	// every loaded centre-line, joined to the active lens/metric colours by id.
	// The whole city is drawn as lines (not buffered ribbons) over the basemap.
	// With PMTiles the overlay is *only* the rankable cores from `overview`; the
	// non-rankable context lines come from the vector tiles. Without PMTiles we
	// fall back to the previous behaviour (overview + loaded borough geometry).
	const mapLineFC = $derived.by(() => {
		type LineFeature = Feature<
			{ type: 'LineString'; coordinates: number[][] },
			StreetViz & { boroughs: string }
		>;
		const feats: LineFeature[] = [];
		// id -> lines; overview (all mode) is the base, full borough geometry
		// overlays/replaces it by id so nothing is drawn twice
		const linesById = new Map<string, number[][][]>();
		if (index?.pmtiles) {
			// tiles supply the faint non-rankable context; the overlay is just the
			// rankable cores, so no per-borough geometry is merged for the city map
			if (overview) {
				for (const [id, lines] of Object.entries(overview.streetLines)) {
					linesById.set(id, lines);
				}
			}
		} else if (boroughTag === 'all') {
			if (overview) {
				for (const [id, lines] of Object.entries(overview.streetLines)) {
					linesById.set(id, lines);
				}
			}
			for (const b of Object.values(geo)) {
				for (const [id, lines] of Object.entries(b.streetLines)) {
					linesById.set(id, lines);
				}
			}
		} else {
			const b = geo[boroughTag];
			if (b) {
				for (const [id, lines] of Object.entries(b.streetLines)) {
					linesById.set(id, lines);
				}
			}
		}
		// the selected street is highlighted from its full per-borough geometry
		// (`mapLines`); draw its coloured core from the same geometry so the
		// highlight and the street coincide at high zoom
		if (selected && linesById.has(selected) && mapLines.length) {
			linesById.set(selected, mapLines);
		}
		for (const [id, lines] of linesById) {
			const entry = index?.streets[id];
			const name = entry?.name ?? id;
			const label = entry?.label ?? name;
			const v = streetViz.get(id) ?? UNKNOWN_VIZ(id, name, label);
			const boroughs = entry?.boroughs?.join('|') ?? '';
			for (const line of lines) {
				if (line.length < 2) continue;
				feats.push({
					type: 'Feature',
					geometry: { type: 'LineString', coordinates: line },
					properties: { ...v, boroughs }
				});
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

	// yellow centre-line overlay for the previewed/pinned street (empty when none).
	// A hovered scatter point previews from the already-loaded `overview` geometry, so
	// hover needs no borough fetch; the pinned selection still uses the full `mapLines`.
	const previewId = $derived(hoveredId ?? selected);
	const previewLines = $derived.by(() => {
		const id = previewId;
		if (!id) return [] as number[][][];
		if (id === selected) return mapLines;
		return overview?.streetLines[id] ?? [];
	});
	const selectedLineFC = $derived.by((): FeatureCollection => {
		if (!previewId) return EMPTY_FC;
		return {
			type: 'FeatureCollection',
			features: previewLines.map((line) => ({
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

			// absolute PMTiles URL for the registered `pmtiles://` protocol
			const pmtilesUrl = idx.pmtiles
				? 'pmtiles://' +
					new URL(asset(`data/${idx.pmtiles}` as Parameters<typeof asset>[0]), location.href).href
				: null;

			map.on('load', () => {
				if (cancelled) return;
				hidePoiLayers(map);

				// vector tiles: faint non-rankable context lines for the whole city.
				// These sit at the bottom; the rankable coloured cores are the
				// client-computed GeoJSON overlay added below.
				if (pmtilesUrl) {
					map.addSource('streets-vec', {
						type: 'vector',
						url: pmtilesUrl,
						// match the archive's zoom range (9–14) so MapLibre requests
						// the right tiles for the whole-city view
						minzoom: 9,
						maxzoom: 14
					});
					map.addLayer({
						id: 'streets-vec-dim',
						type: 'line',
						source: 'streets-vec',
						'source-layer': 'streets',
						// the whole-city fit lands at ~zoom 9.2 on desktop (width-limited
						// to ~8.4 on mobile, where context appears once zoomed past 9);
						// zoom-9 context tiles are ~700 KiB total
						minzoom: 9,
						filter: ['==', ['get', 'rankable'], 0],
						layout: { 'line-cap': 'round', 'line-join': 'round' },
						paint: {
							'line-color': '#242c3d',
							'line-width': DIM_WIDTH,
							'line-opacity': 0.28
						}
					});
				}

				map.addSource('streets', { type: 'geojson', data: mapLineFC });
				// non-rankable streets sit underneath as faint centre-lines
				map.addLayer({
					id: 'streets-dim',
					type: 'line',
					source: 'streets',
					filter: ['!', ['get', 'rankable']],
					layout: { 'line-cap': 'round', 'line-join': 'round' },
					paint: {
						// constant (not the feature colour) so ranked streets the
						// legend brush leaves out drop to the same grey
						'line-color': '#242c3d',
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

				// hover + click on the tile context and both overlay line layers.
				// Vector-tile features only carry `id`, so stats are resolved from
				// the index by id rather than read off `properties`.
				for (const layerId of ['streets-ranked', 'streets-dim', 'streets-vec-dim']) {
					if (!map.getLayer(layerId)) continue;
					map.on('mousemove', layerId, (e) => {
						const f = e.features?.[0];
						if (!f) return;
						// a ranked street on the dim layer was brushed out by the legend
						if (layerId === 'streets-dim' && f.properties?.rankable === true) return;
						const p = cityTipProps(f.properties?.id as string | undefined);
						if (!p) return;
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
						const f = e.features?.[0];
						if (layerId === 'streets-dim' && f?.properties?.rankable === true) return;
						const id = f?.properties?.id as string | undefined;
						if (id) selected = id;
					});
				}

				applyCityFilters(map, boroughTag, legendBinRange);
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
	// borough filter + legend brush: keep the tile context + overlay layers to the
	// active borough, and only the brushed colours on the ranked layers. This is
	// a filter change only (no setData), so it can follow the brush live.
	$effect(() => {
		const tag = boroughTag;
		const bins = legendBinRange;
		const ready = cityMapReady;
		const map = cityMap;
		if (!map || !ready) return;
		applyCityFilters(map, tag, bins);
	});

	// ---- per-street inset map ------------------------------------------------
	let streetMapEl = $state<HTMLDivElement | null>(null);
	let streetMapReady = $state(false);
	let streetMap: MlMap | null = null;
	let streetPopup: MlPopup | null = null;
	let lastStreetFit: string | null = null;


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
						'circle-color': ['get', 'color'] as any,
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

	// x = venue count, y = the ACTIVE metric under the active lens — raw keeps
	// points comparable across lenses, the metric toggle re-plots the y axis;
	// streets without a value for the metric (e.g. length-based ones on unknown
	// length) drop out; small first so big streets draw on top
	const scatterPts = $derived(
		scored.filter((p) => p.metric != null).sort((a, b) => a.n - b.n)
	);
	const scatterMaxN = $derived(Math.max(10, ...scatterPts.map((p) => p.n)));
	// no clamping — a stretched axis is fine, clipped points are not
	const scatterYDomain = $derived.by(() => {
		if (metric === 'raw') return [0, 1];
		const vals = scatterPts.map((p) => p.metric as number);
		if (!vals.length) return [0, 1];
		return [0, Math.max(...vals)];
	});

	type ScatterPt = (typeof scatterPts)[number];
	/** 1-based rank of every scored street under the active lens + metric */
	const rankById = $derived(new Map(scoredSorted.map((p, i) => [p.id, i + 1])));
	/** metric value at the top-10% cut (descending order) — the shaded band's floor */
	const scatterTop10 = $derived.by(() => {
		if (scoredSorted.length < 10) return null;
		return scoredSorted[Math.floor(scoredSorted.length * 0.1)].metric as number;
	});
	/** the reference line: 1× for length-adjusted (by construction), else the median */
	const scatterRef = $derived(
		metric === 'length'
			? { y: 1, label: 'as expected for its length (1×)', short: 'expected (1×)' }
			: { y: areaMedian, label: `median street · ${fmtMetric(areaMedian)}`, short: `median ${fmtMetric(areaMedian)}` }
	);
	/** below this plot width (phones) the annotations switch to their short labels */
	const NARROW_PLOT = 420;
	/** called-out points: the leader, the busiest street, and the pinned selection */
	type ScatterNote = {
		id: string;
		kind: 'top' | 'busiest' | 'selected';
		x: number;
		y: number;
		label: string;
		short: string;
	};
	const scatterNotes = $derived.by(() => {
		const notes: ScatterNote[] = [];
		const name = (p: ScatterPt) => p.label ?? p.name;
		const top = scoredSorted[0];
		if (top) {
			const label = `#1 ${name(top)}`;
			notes.push({ id: top.id, kind: 'top', x: top.n, y: top.metric as number, label, short: label });
		}
		let busiest: ScatterPt | null = null;
		for (const p of scatterPts) if (!busiest || p.n > busiest.n) busiest = p;
		if (busiest && busiest.id !== top?.id) {
			notes.push({
				id: busiest.id,
				kind: 'busiest',
				x: busiest.n,
				y: busiest.metric as number,
				label: `${name(busiest)}: most venues, #${rankById.get(busiest.id) ?? '—'}`,
				short: `most venues: #${rankById.get(busiest.id) ?? '—'}`
			});
		}
		const sel = selected ? scatterPts.find((p) => p.id === selected) : undefined;
		if (sel && !notes.some((n) => n.id === sel.id)) {
			notes.push({ id: sel.id, kind: 'selected', x: sel.n, y: sel.metric as number, label: name(sel), short: name(sel) });
		}
		return notes;
	});
	type Box = { x0: number; y0: number; x1: number; y1: number };
	/** the reference-line label stops short of the right edge, where the busiest street's ring sits */
	const REF_LABEL_INSET = 24;
	const overlaps = (a: Box, b: Box) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
	// candidate label offsets from the point, nearest first (smart placement
	// anchors the text towards the point, so the box hangs off the anchor)
	const NOTE_OFFSETS: [number, number][] = [
		[44, -26], [-44, -26], [44, 30], [-44, 30],
		[70, -46], [-70, -46], [70, 50], [-70, 50],
		[-30, -64], [30, -64], [-30, 64], [30, 64],
		[0, -44], [0, 46], [-100, -80], [100, -80]
	];
	/**
	 * Place each callout label inside the plot, clear of the reference-line and
	 * band labels and of the other callouts' rings and labels; the first
	 * collision-free candidate wins, else the first one that fits.
	 */
	function layoutNotes(
		xScale: (v: number) => number,
		yScale: (v: number) => number,
		w: number,
		h: number
	): { note: ScatterNote; text: string; x: number; y: number }[] {
		const narrow = w < NARROW_PLOT;
		const refText = (narrow ? scatterRef.short : scatterRef.label).length * 6.1;
		const refY = yScale(scatterRef.y);
		// fixed labels: the reference line's (inset by REF_LABEL_INSET) and the band's
		const fixed: Box[] = [
			{ x0: w - REF_LABEL_INSET - refText - 4, y0: refY - 18, x1: w - REF_LABEL_INSET + 4, y1: refY }
		];
		if (scatterTop10 != null) fixed.push({ x0: w - 72, y0: 0, x1: w, y1: 18 });
		const blocked: Box[] = [...fixed];
		// a leader line must not cut through a fixed label either
		const crosses = (x0: number, y0: number, x1: number, y1: number) =>
			fixed.some((b) =>
				[0.2, 0.4, 0.6, 0.8].some((t) => {
					const x = x0 + (x1 - x0) * t;
					const y = y0 + (y1 - y0) * t;
					return x > b.x0 && x < b.x1 && y > b.y0 && y < b.y1;
				})
			);
		const pts = scatterNotes.map((n) => ({ n, px: xScale(n.x), py: yScale(n.y) }));
		for (const { px, py } of pts) blocked.push({ x0: px - 13, y0: py - 13, x1: px + 13, y1: py + 13 });
		const out: { note: ScatterNote; text: string; x: number; y: number }[] = [];
		for (const { n, px, py } of pts) {
			const text = narrow ? n.short : n.label;
			const est = text.length * 6.1;
			let pick: { x: number; y: number } | null = null;
			// tiers: clear of everything > clear of labels (leader may cross) > merely fits
			let clearLabels: { x: number; y: number; box: Box } | null = null;
			let fallback: { x: number; y: number } | null = null;
			for (const [dx, dy] of NOTE_OFFSETS) {
				const lx = px + dx;
				const ly = py + dy;
				const box: Box = {
					x0: dx > 0 ? lx : dx < 0 ? lx - est : lx - est / 2,
					x1: dx > 0 ? lx + est : dx < 0 ? lx : lx + est / 2,
					y0: dy < 0 ? ly - 13 : ly,
					y1: dy < 0 ? ly : ly + 13
				};
				if (box.x0 < 0 || box.x1 > w || box.y0 < -6 || box.y1 > h) continue;
				fallback ??= { x: lx, y: ly };
				if (blocked.some((b) => overlaps(b, box))) continue;
				clearLabels ??= { x: lx, y: ly, box };
				if (!crosses(px, py, lx, ly)) {
					pick = { x: lx, y: ly };
					blocked.push(box);
					break;
				}
			}
			if (!pick && clearLabels) blocked.push(clearLabels.box);
			const pos = pick ??
				(clearLabels && { x: clearLabels.x, y: clearLabels.y }) ??
				fallback ?? { x: Math.max(est / 2, Math.min(w - est / 2, px)), y: Math.max(14, py - 40) };
			out.push({ note: n, text, ...pos });
		}
		return out;
	}
	/** family-level mix (active lens) for the tooltip's stacked strip */
	function familyStrip(p: PolyProps): [string, number][] {
		const agg = new Map<string, number>();
		for (const [label, c] of countsFor(p)) agg.set(famOf(label), (agg.get(famOf(label)) ?? 0) + c);
		return [...agg.entries()].sort((a, b) => b[1] - a[1]);
	}
	/** leaderboard mini-bar width (%) on the colour ramp's domain */
	function boardPct(v: number): number {
		const [lo, hi] = metricDomain;
		if (!(hi > lo)) return v * 100;
		return Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
	}
	function fmtLength(m: number): string {
		return m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m)} m`;
	}
	const metricName = $derived(
		metric === 'raw'
			? 'Simpson'
			: metric === 'length'
				? 'vs. length'
				: metric === 'density'
					? 'kinds / 100 m'
					: 'rarity-weighted'
	);

	// ---------------------------------------------------- detail: the mix treemap
	/** one tile per cuisine; in the specific lens tiles are grouped under their family */
	type MixNode = { name: string; fam: string; count?: number; children?: MixNode[] };
	type MixTile = HierarchyRectangularNode<MixNode>;
	function mixHierarchy(counts: [string, number][], grouped: boolean): HierarchyNode<MixNode> {
		let children: MixNode[];
		if (grouped) {
			const byFam = new Map<string, MixNode[]>();
			for (const [label, c] of counts) {
				const f = famOf(label);
				if (!byFam.has(f)) byFam.set(f, []);
				byFam.get(f)!.push({ name: label, fam: f, count: c });
			}
			children = [...byFam].map(([f, kids]) => ({ name: f, fam: f, children: kids }));
		} else {
			children = counts.map(([label, c]) => ({ name: label, fam: famOf(label), count: c }));
		}
		return hierarchy<MixNode>({ name: '', fam: '', children })
			.sum((d) => d.count ?? 0)
			.sort((a, b) => (b.value ?? 0) - (a.value ?? 0));
	}
	/** WCAG relative luminance → light or dark tile text */
	function inkOn(hex: string): string {
		const ch = (i: number) => {
			const v = parseInt(hex.slice(i, i + 2), 16) / 255;
			return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
		};
		const l = 0.2126 * ch(1) + 0.7152 * ch(3) + 0.0722 * ch(5);
		return l > 0.2 ? '#0b0e14' : '#f4f6fb';
	}
	/** fit a label into `px` pixels of 11px text (≈6.2 px a glyph) */
	function fitLabel(text: string, px: number): string {
		const max = Math.floor(px / 6.2);
		if (max < 3) return '';
		return text.length <= max ? text : `${text.slice(0, Math.max(1, max - 1))}…`;
	}
	let mixHover = $state<string | null>(null);
	/**
	 * Treemap tile picked to list its venues, as an inset legend key (the
	 * family, or `family/label` in the specific lens — the same key `venueKind`
	 * gives a venue). Picking also shows only that kind on the street map.
	 */
	let mixPick = $state<string | null>(null);
	const tileKey = (d: { name: string; fam: string }) => (fine ? `${d.fam}/${d.name}` : d.name);
	function pickTile(key: string) {
		if (mixPick === key) {
			clearPick();
			return;
		}
		mixPick = key;
		hiddenKinds = mapKinds.filter((i) => i.k !== key).map((i) => i.k);
	}
	function clearPick() {
		mixPick = null;
		resetMapKinds();
	}
	/** every venue of the picked kind on the street (the full list, not the sample) */
	const pickVenues = $derived(
		mixPick
			? mapVenues
					.filter((v) => venueKind(v) === mixPick)
					.sort((a, b) => a.name.localeCompare(b.name))
			: []
	);
	// a family toggle can remove the picked tile: drop the pick with it
	let lastActiveKey = '';
	$effect(() => {
		const k = active.join('|');
		if (k === lastActiveKey) return;
		lastActiveKey = k;
		untrack(() => {
			if (mixPick) clearPick();
		});
	});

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
	/** running share of "different" pairs after each draw, per toy street */
	const toyHistory = $state<Record<string, number[]>>({});
	const TOY_MAX_TRIALS = 2000;
	let lastPair = $state<{ a: string; b: string; same: boolean } | null>(null);
	function drawPair() {
		const pick = () => toyMenu[Math.floor(Math.random() * toyMenu.length)];
		const a = pick();
		const b = pick();
		// read back through the $state proxy: `x ??= {}` would return the raw object
		if (!toyTrials[toyKey]) toyTrials[toyKey] = { trials: 0, diff: 0 };
		if (!toyHistory[toyKey]) toyHistory[toyKey] = [];
		const t = toyTrials[toyKey];
		if (t.trials >= TOY_MAX_TRIALS) return;
		t.trials += 1;
		const same = a === b;
		if (!same) t.diff += 1;
		toyHistory[toyKey].push(t.diff / t.trials);
		lastPair = { a, b, same };
	}
	function drawMany(k: number) {
		for (let i = 0; i < k; i++) drawPair();
	}
	/** the running estimate, thinned to ≤ ~300 points so long runs stay cheap */
	const toyLine = $derived.by(() => {
		const h = toyHistory[toyKey] ?? [];
		const step = Math.max(1, Math.ceil(h.length / 300));
		const out: { t: number; share: number }[] = [];
		for (let i = 0; i < h.length; i += step) out.push({ t: i + 1, share: h[i] });
		if (h.length && out[out.length - 1].t !== h.length) out.push({ t: h.length, share: h[h.length - 1] });
		return out;
	});
	const toyXMax = $derived(Math.max(20, toyStats.trials));
	/** 95% sampling band: each pair is a Bernoulli(D) draw, so SE = √(D(1−D)/t) */
	const toyFunnel = $derived.by(() => {
		const d = toySimpson;
		const out: { t: number; lo: number; hi: number }[] = [];
		const n = toyXMax;
		const step = Math.max(1, Math.ceil(n / 120));
		for (let t = 1; t <= n; t += step) {
			const half = 1.96 * Math.sqrt((d * (1 - d)) / t);
			out.push({ t, lo: Math.max(0, d - half), hi: Math.min(1, d + half) });
		}
		if (out[out.length - 1]?.t !== n) {
			const half = 1.96 * Math.sqrt((d * (1 - d)) / n);
			out.push({ t: n, lo: Math.max(0, d - half), hi: Math.min(1, d + half) });
		}
		return out;
	});
	const WORDS = ['one kind of place', 'very mixed'];

	const fmtPct = (v: number) => `${Math.round(v * 100)}%`;
</script>

<svelte:head>
	<title>diverse-streets — which London street has the most diverse food scene?</title>
	<meta
		name="description"
		content="Measuring cuisine diversity on London streets with the Simpson index. Independent venues across London boroughs, scored street by street. Data: FSA FHRS open data, OpenStreetMap and Foursquare OS Places."
	/>
	<meta name="viewport" content="width=device-width, initial-scale=1" />
</svelte:head>

<div class="page mx-auto grid max-w-[1100px] gap-4 p-3 sm:p-4">
	{#if !index}
		<section class="card rounded-2xl border border-line bg-panel p-4 sm:p-5" aria-live="polite">
			<p class="kicker mt-0 mb-2.5 text-[0.68rem] uppercase tracking-[0.16em] text-accent">a diverse-streets study</p>
			<h1 class="mt-0 mb-3 max-w-[20ch] text-[clamp(1.7rem,5.5vw,2.8rem)] leading-[1.12]">Which street has the most <em class="not-italic text-accent">diverse</em> food scene?</h1>
			{#if loadError}
				<p class="note mt-3.5 mb-0 rounded-[10px] border border-line-strong bg-elevated px-3 py-2.5 text-[0.85rem] text-ink-soft">{loadError}</p>
			{:else}
				<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">Loading the London street index…</p>
			{/if}
		</section>
	{:else}
		{#if loadError}
			<section class="card rounded-2xl border border-line bg-panel p-4 sm:p-5" aria-live="polite"><p class="note mt-3.5 mb-0 rounded-[10px] border border-line-strong bg-elevated px-3 py-2.5 text-[0.85rem] text-ink-soft">{loadError}</p></section>
		{/if}
	<!-- ============================== hero -->
	<header class="hero px-1 pt-7 pb-1.5">
		<p class="kicker mt-0 mb-2.5 text-[0.68rem] uppercase tracking-[0.16em] text-accent">a diverse-streets study · {area}</p>
		<h1 class="mt-0 mb-3 max-w-[20ch] text-[clamp(1.7rem,5.5vw,2.8rem)] leading-[1.12]">Which street has the most <em class="not-italic text-accent">diverse</em> food scene?</h1>
		<p class="lede mt-0 mb-4 max-w-[56ch] text-ink-muted">
			Not the most restaurants — the most <strong>varied</strong>. We scored every
			street with the <strong>Simpson diversity index</strong>: the chance that two
			venues picked at random serve different cuisines.
		</p>
		<div class="hero-chips flex flex-wrap gap-2">
			<span class="chip big rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft cursor-default">{ranked.length} streets scored</span>
			<span class="chip big rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft cursor-default">{ranked.reduce((s, p) => s + p.n, 0)} venues</span>
			<span class="chip big rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft cursor-default">best: {leaderboard[0]?.label ?? leaderboard[0]?.name ?? '—'} ({fmtMetric(leaderboard[0]?.metric ?? null)})</span>
		</div>
		<div class="borough-picker mt-3 flex flex-wrap gap-2" role="group" aria-label="borough">
			<button class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', boroughTag === 'all' && 'border-accent text-accent')} onclick={() => pickBorough('all')}>
				{allLabel}
			</button>
			{#each boroughs as b (b.tag)}
				<button class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', boroughTag === b.tag && 'border-accent text-accent')} onclick={() => pickBorough(b.tag)}>
					{b.name}
				</button>
			{/each}
		</div>
	</header>

	<!-- ============================== search -->
	<section class="card search-card rounded-2xl border border-line bg-panel p-4 sm:p-5" aria-labelledby="search-title">
		<h2 id="search-title" class="mt-0 mb-2.5 text-[1.05rem]">Find a street</h2>
		<p class="hint mt-0 mb-3 text-[0.78rem] text-ink-dim">
			Search any of the {streetIds.length.toLocaleString()} named streets in the {boroughs.length} boroughs
			— scored or not.
		</p>
		<div class="search-box relative" bind:this={searchEl}>
			<input
				id="street-search"
				class="w-full rounded-[10px] border border-line-strong bg-panel-2 px-3.5 py-[11px] text-[0.95rem] text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none"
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
				placeholder="Search any street in the {boroughs.length} boroughs…"
				aria-label="Search for a street by name"
				role="combobox"
				aria-autocomplete="list"
				aria-controls="street-search-results"
				aria-expanded={searchOpen && debouncedQuery.trim() !== ''}
				aria-activedescendant={activeDescendant}
				autocomplete="off"
				spellcheck="false"
			/>
			{#if searchOpen && debouncedQuery.trim()}
				<div
					class="search-results absolute left-0 right-0 top-[calc(100%+6px)] z-20 m-0 list-none overflow-hidden rounded-[10px] border border-line-strong bg-panel-3 p-1 shadow-[0_12px_28px_rgba(0,0,0,0.45)]"
					id="street-search-results"
					role="listbox"
					aria-label="Street search results"
					style="height: {Math.min(320, Math.max(48, searchResults.length * 40 + 8))}px"
				>
					{#if searchResults.length === 0}
						<p class="sr-empty p-2.5 text-[0.82rem] text-ink-dim">No street matches “{debouncedQuery}”.</p>
					{:else}
						<VList
							bind:this={vlist}
							data={searchResults}
							getKey={(r) => r.id}
							itemSize={40}
							style="height: 100%"
						>
							{#snippet children(r, i)}
								<button
									id="search-opt-{i}"
									class={cn('search-result flex w-full cursor-pointer items-baseline gap-2.5 rounded-lg border-0 bg-transparent px-2.5 py-2 text-left text-[0.85rem] text-ink hover:bg-[#1e2637] focus-visible:bg-[#1e2637] focus-visible:outline-none', i === activeIndex && 'bg-[#1e2637] outline-none')}
									role="option"
									aria-selected={i === activeIndex}
									onclick={() => selectStreet(r.id)}
									onmousemove={() => (activeIndex = i)}
								>
									<span class="sr-name min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap">{r.label ?? r.name}</span>
									<span class="sr-borough flex-none text-[0.72rem] text-ink-dim">{boroughLabel(r.id)}</span>
									<span class="sr-count flex-none text-[0.72rem] text-accent tabular-nums">{venueCount(r.id)} venue{venueCount(r.id) === 1 ? '' : 's'}</span>
								</button>
							{/snippet}
						</VList>
					{/if}
				</div>
			{/if}
		</div>
	</section>

	<!-- ============================== explainer -->
	<section class="card rounded-2xl border border-line bg-panel p-4 sm:p-5" aria-labelledby="why-title">
		<h2 id="why-title" class="mt-0 mb-2.5 text-[1.05rem]">Why not just count restaurants?</h2>
		<p>
			Two streets can each have 40 venues and feel nothing alike. Counting can't tell
			them apart — diversity can. Pick a street and draw random pairs; the share of
			pairs that come back <em>different</em> converges to its Simpson index — the same
			number the map shows.
		</p>
		<div class="toy-picker my-3.5 flex flex-wrap gap-2" role="tablist" aria-label="example streets">
			{#each toys as t (t.key)}
				<button
					class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-left text-[0.78rem] leading-[1.35] text-ink-soft', toyKey === t.key && 'border-accent text-accent')}
					onclick={() => (toyKey = t.key)}
					aria-pressed={toyKey === t.key}
				>
					<strong>{t.name}</strong> — {t.blurb}
				</button>
			{/each}
		</div>

		<div class="toy-grid grid gap-3.5">
			<div class="toy-dots flex flex-wrap gap-[5px] rounded-xl bg-panel-2 p-3" aria-hidden="true">
				{#each Object.entries(toy.counts) as [fam, count] (fam)}
					{#each Array(count) as _, i (i)}
						<span class="dot inline-block h-3.5 w-3.5 rounded-full" style="background: {famColor(fam)}" title={famLabel(fam)}></span>
					{/each}
				{/each}
			</div>
			<div class="toy-play">
				<div class="flex flex-wrap gap-2">
					<button class="primary cursor-pointer rounded-[10px] border-0 bg-accent px-4 py-2.5 font-semibold text-bg active:translate-y-px" onclick={() => drawPair()}>
						Sample two random venues
					</button>
					<button class="toy-many cursor-pointer rounded-[10px] border border-line-strong bg-panel-2 px-3.5 py-2.5 text-[0.85rem] text-ink-soft active:translate-y-px disabled:cursor-default disabled:opacity-40" onclick={() => drawMany(50)} disabled={toyStats.trials >= TOY_MAX_TRIALS}>
						+50 pairs
					</button>
				</div>
				{#if lastPair}
					<div class="pair mt-3 flex flex-wrap items-center gap-2.5">
						<span class="pair-chip rounded-full px-3 py-1 text-[0.8rem] font-bold text-bg" style="background: {famColor(lastPair.a)}">{famLabel(lastPair.a)}</span>
						<span class={cn('pair-vs min-w-[72px] text-center text-[0.85rem] italic text-ink-muted', lastPair.same && 'font-semibold not-italic text-danger')}>{lastPair.same ? 'same' : 'different!'}</span>
						<span class="pair-chip rounded-full px-3 py-1 text-[0.8rem] font-bold text-bg" style="background: {famColor(lastPair.b)}">{famLabel(lastPair.b)}</span>
					</div>
				{/if}
				<p class="toy-tally mt-2.5 mb-0 text-[0.85rem] text-ink-muted">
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

		{#if toyLine.length}
			{@const last = toyLine[toyLine.length - 1]}
			<div class="toy-converge mt-3.5">
				<div class="h-[170px] text-ink-muted sm:h-[190px]">
					<LineChart
						data={toyLine}
						x="t"
						y="share"
						xDomain={[1, toyXMax]}
						yDomain={[0, 1]}
						padding={{ left: 30, bottom: 22, top: 12, right: 40 }}
						grid={{ x: false, y: true }}
						rule={false}
						props={{
							spline: { stroke: '#fde725', strokeWidth: 2 },
							xAxis: { format: (v) => String(Math.round(Number(v))), tickMarks: false },
							yAxis: { format: (v) => `${Math.round(Number(v) * 100)}%`, tickMarks: false, ticks: [0, 0.5, 1] }
						}}
					>
						{#snippet belowMarks()}
							<!-- where 95% of runs of this length land: the estimate should stay inside -->
							<Area data={toyFunnel} x="t" y0="lo" y1="hi" fill="#fde725" fillOpacity={0.09} />
							<AnnotationLine
								y={toySimpson}
								label="true index {toySimpson.toFixed(2)}"
								labelPlacement="top-left"
								labelXOffset={4}
								labelYOffset={3}
								props={{
									line: { class: 'stroke-ink-soft [stroke-dasharray:4_3]', strokeWidth: 1.2 },
									label: { class: 'fill-ink-soft text-[11px] font-semibold', stroke: '#0e121b', strokeWidth: 3 }
								}}
							/>
						{/snippet}
						{#snippet aboveMarks()}
							<AnnotationPoint
								x={last.t}
								y={last.share}
								r={3.5}
								label={fmtPct(last.share)}
								labelPlacement="right"
								labelXOffset={5}
								props={{
									circle: { class: 'fill-accent stroke-bg pointer-events-none', strokeWidth: 1.5 },
									label: { class: 'fill-accent text-[11px] font-bold tabular-nums', stroke: '#0e121b', strokeWidth: 3 }
								}}
							/>
						{/snippet}
						{#snippet tooltip({ context })}
							{@const tipT = (context?.tooltip?.data as { t?: number } | undefined)?.t}
							{@const tipShare = tipT ? toyHistory[toyKey]?.[tipT - 1] : undefined}
							{@const tip = tipT && tipShare != null ? { t: tipT, share: tipShare } : undefined}
							{#if tip}
								<Tooltip.Root>
									<div class="grid gap-0.5 text-[0.75rem]">
										<strong class="text-ink">after {tip.t} pair{tip.t === 1 ? '' : 's'}</strong>
										<span class="text-ink-muted">{fmtPct(tip.share)} came back different</span>
										<span class="text-ink-dim">off the true {toySimpson.toFixed(2)} by {Math.abs(tip.share - toySimpson).toFixed(2)}</span>
									</div>
								</Tooltip.Root>
							{/if}
						{/snippet}
					</LineChart>
				</div>
				<p class="hint mt-1 mb-0 text-[0.78rem] text-ink-dim">
					The yellow line is the running share of different pairs; it settles onto the dashed
					true index. The shaded funnel is where 95% of runs this long would land — each pair is
					a coin flip weighted by the index, so the funnel narrows as √(pairs).
				</p>
			</div>
		{/if}
	</section>

	<!-- ============================== lenses -->
	<section class="card rounded-2xl border border-line bg-panel p-4 sm:p-5" aria-labelledby="lens-title">
		<h2 id="lens-title" class="mt-0 mb-2.5 text-[1.05rem]">Cuisine lenses</h2>
		<p class="hint mt-0 mb-3 text-[0.78rem] text-ink-dim">
			Score against broad families or the finest cuisines we can name — and untick
			families to ask “how diverse is this street <em>without them</em>?” The map,
			leaderboard and detail card all follow.
		</p>
		<div class="gran mb-2.5 flex flex-wrap gap-1.5" role="group" aria-label="cuisine granularity">
			<button class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', !fine && 'border-accent text-accent')} onclick={() => { hoveredId = null; fine = false; }}>broad families</button>
			<button class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', fine && 'border-accent text-accent')} onclick={() => { hoveredId = null; fine = true; }}>specific cuisines</button>
		</div>
		<div class="toggles flex flex-wrap gap-1.5">
			{#each families as f (f)}
				<button
					class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', !active.includes(f) && 'opacity-35 line-through')}
					onclick={() => {
						hoveredId = null;
						active = active.includes(f) ? active.filter((x) => x !== f) : [...active, f];
					}}
				>
					{famLabel(f)}
				</button>
			{/each}
		</div>
		<div class="gran mt-3.5 mb-2.5 flex flex-wrap gap-1.5" role="group" aria-label="normalisation">
			<button class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', metric === 'raw' && 'border-accent text-accent')} onclick={() => { hoveredId = null; metric = 'raw'; }}>
				raw Simpson
			</button>
			<button class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', metric === 'length' && 'border-accent text-accent')} onclick={() => { hoveredId = null; metric = 'length'; }}>
				length-adjusted
			</button>
			<button class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', metric === 'density' && 'border-accent text-accent')} onclick={() => { hoveredId = null; metric = 'density'; }}>
				kinds / 100 m
			</button>
			<button class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', metric === 'rarity' && 'border-accent text-accent')} onclick={() => { hoveredId = null; metric = 'rarity'; }}>
				rarity-weighted
			</button>
		</div>
		<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">
			raw = the pairwise Simpson index; length-adjusted = score ÷ the value expected for a
			street of that length (&gt;1 = more diverse than expected); density = cuisine kinds per
			100 m; rarity = an effective cuisine count where each cuisine is weighted by how rare
			it is city-wide (its surprise in bits), so an even mix of rare cuisines outranks an
			even mix of common ones at the same Simpson score. Raw Simpson is already only weakly
			length-dependent. The raw map colour ramp is log-scaled on the concentration so the
			most diverse streets stand out; length-adjusted, density and rarity ramps stay linear.
		</p>
	</section>

	<!-- ============================== map -->
	<section class="card rounded-2xl border border-line bg-panel p-4 sm:p-5" aria-labelledby="map-title">
		<div class="sec-head flex flex-wrap items-baseline justify-between gap-2">
			<h2 id="map-title" class="mt-0 mb-2.5 text-[1.05rem]">The map</h2>
			<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">tap a street for its full breakdown{active.length < families.length ? ' · scores reflect your active cuisines' : ''}</p>
		</div>
		<div class="legend mb-2 max-w-[460px]" role="group" aria-label="Colour legend and street filter">
			<!-- histogram of scored streets over the colour ramp; drag to filter -->
			<div
				class={cn(
					'legend-hist relative h-[46px] rounded-md',
					'has-[input:focus-visible]:outline-2 has-[input:focus-visible]:outline-offset-2 has-[input:focus-visible]:outline-accent',
					'[&_.lc-brush-context]:cursor-crosshair'
				)}
				ondblclickcapture={() => (legendRange = null)}
			>
				<Chart
					xDomain={[0, 1]}
					yDomain={[0, legendMaxCount]}
					yScale={legendYScale}
					padding={{ top: 2, bottom: 8 }}
					brush={{
						axis: 'x',
						x: legendRange ?? [null, null],
						handleSize: 14,
						minExtent: { x: 1 / LEGEND_BINS },
						constrain: constrainLegend,
						onChange: onLegendBrush,
						onBrushEnd: onLegendBrush,
						classes: {
							range: 'border-x-2 border-accent bg-transparent',
							handle: 'bg-transparent'
						}
					}}
				>
					{#snippet children({ context })}
						<Svg>
							{#each legendBins as b (b.i)}
								{@const on = inLegend(b.i)}
								{@const x0 = context.xScale(b.t0)}
								{@const w = Math.max(1, context.xScale(b.t1) - x0 - 1)}
								{@const y = b.count ? Math.min(context.yScale(b.count), context.height - 1.5) : context.height}
								<g opacity={on ? 1 : 0.22}>
									<title>{legendBinTitle(b)}</title>
									<rect x={x0 + 0.5} y={y} width={w} height={context.height - y} fill={b.color} />
									<!-- the ramp itself, as a continuous strip under the bars -->
									<rect x={x0} y={context.height + 3} width={context.xScale(b.t1) - x0 + 0.5} height={5} fill={b.color} />
								</g>
							{/each}
						</Svg>
					{/snippet}
				</Chart>
				<!-- keyboard / screen-reader access to the same range -->
				<input
					type="range"
					class="sr-only"
					min="0"
					max={LEGEND_BINS - 1}
					step="1"
					value={legendBinRange?.[0] ?? 0}
					aria-label="Lowest colour shown on the map"
					aria-valuetext={legendBinTitle(legendBins[legendBinRange?.[0] ?? 0])}
					oninput={(e) => setLegendBins(+e.currentTarget.value, legendBinRange?.[1] ?? LEGEND_BINS)}
				/>
				<input
					type="range"
					class="sr-only"
					min="1"
					max={LEGEND_BINS}
					step="1"
					value={legendBinRange?.[1] ?? LEGEND_BINS}
					aria-label="Highest colour shown on the map"
					aria-valuetext={legendBinTitle(legendBins[(legendBinRange?.[1] ?? LEGEND_BINS) - 1])}
					oninput={(e) => setLegendBins(legendBinRange?.[0] ?? 0, +e.currentTarget.value)}
				/>
			</div>
			<div class="mt-0.5 flex justify-between gap-2.5">
				<span class="word text-[0.72rem] italic text-ink-dim">
					{metric === 'length' ? 'below length' : metric === 'density' ? 'few kinds' : metric === 'rarity' ? 'common mix' : 'one kind of place'}
				</span>
				<span class="word text-[0.72rem] italic text-ink-dim">
					{metric === 'length' ? 'above length' : metric === 'density' ? 'many kinds' : metric === 'rarity' ? 'rare mix' : 'very mixed'}
				</span>
			</div>
			<p class="legend-readout mt-1 mb-0 min-h-[1.3em] text-[0.78rem] text-ink-dim" aria-live="polite">
				{#if legendBinRange}
					{#if legendStreets.length}
						<span class="text-ink-soft">{LEGEND_METRIC_NAME[metric]} {metricNum(legendStreets[legendStreets.length - 1].metric)}–{fmtMetric(legendStreets[0].metric)}</span>
						· {legendStreets.length} of {scoredSorted.length} scored streets
					{:else}
						no scored streets in this colour range
					{/if}
					· <button type="button" class="legend-clear cursor-pointer border-0 bg-transparent p-0 text-accent underline underline-offset-2" onclick={() => (legendRange = null)}>show all</button>
				{:else}
					drag across the bars to filter the map
				{/if}
			</p>
		</div>
		<div class="map relative h-[58vh] min-h-[320px] max-h-[640px] cursor-pointer overflow-hidden rounded-xl bg-map sm:h-[62vh] sm:min-h-[380px]" role="img" aria-label="Map of streets coloured by cuisine diversity" data-preview-id={previewId ?? ''}>
			<div bind:this={cityMapEl} class="map-canvas h-full w-full"></div>
			{#if !cityMapReady}
				<p class={cn('hint absolute inset-0 m-0 grid place-items-center p-4 text-[0.78rem] text-ink-dim pointer-events-none', 'map-loading')}>rendering the map…</p>
			{/if}
		</div>
		<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">
			The legend is a histogram of the scored streets along the colour ramp (bar height ∝ √ count): drag across it to keep only that slice of the range — streets outside it turn grey here and fade in the scatter below (click outside the selection or “show all” to clear). Dimmed streets have fewer than {MIN_N} venues or are shorter than {Math.round(MIN_LENGTH_M)} m — too small a sample or too short a street to score honestly. In <strong>raw</strong> mode the colour ramp is log-scaled on the concentration (1 − Simpson = Σp²), so the most diverse streets get more of the yellow end; length-adjusted, density and rarity stay linear (with a percentile clamp).
		</p>
	</section>

	<!-- ============================== size vs diversity scatter -->
	<section class="card rounded-2xl border border-line bg-panel p-4 sm:p-5" aria-labelledby="scatter-title">
		<div class="sec-head flex flex-wrap items-baseline justify-between gap-2">
			<h2 id="scatter-title" class="mt-0 mb-2.5 text-[1.05rem]">
				{metric === 'length'
					? 'Size vs. length-adjusted diversity'
					: metric === 'density'
						? 'Size vs. richness density'
						: metric === 'rarity'
							? 'Size vs. rarity-weighted diversity'
							: 'Size vs. raw diversity'}
			</h2>
			<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">every scored street with a value for this metric · y = {metric === 'raw' ? 'raw Simpson' : metric === 'length' ? 'Simpson ÷ length-expected' : metric === 'density' ? 'kinds per 100 m' : 'rarity-weighted kinds'} · tap a point for its breakdown · hover a point to preview it on the map{active.length < families.length ? ' · scores reflect your active cuisines' : ''}</p>
		</div>
		<div class="scatter h-[280px] text-ink-muted sm:h-[340px]">
			<ScatterChart
				data={scatterPts}
				x={(d) => d.n}
				y={(d) => d.metric ?? 0}
				xDomain={[0, scatterMaxN]}
				yDomain={scatterYDomain}
				padding={{ left: 36, bottom: 40, top: 14, right: 14 }}
				grid={{ x: false, y: true }}
				highlight={{ lines: false, points: true, axis: 'none' }}
				props={{
					xAxis: {
						format: (v) => String(Math.round(Number(v))),
						label: 'scored venues on the street →',
						labelPlacement: 'end',
						labelProps: { class: 'fill-ink-dim text-[11px]' }
					},
					yAxis: { format: (v) => Number(v).toFixed(1), tickMarks: false }
				}}
			>
				{#snippet belowMarks({ context })}
					<!-- annotations sit under the points so they never steal a click -->
					{#if scatterTop10 != null}
						<AnnotationRange
							y={[scatterTop10, scatterYDomain[1]]}
							pattern={{ size: 7, lines: { rotate: -45, color: '#fde725', opacity: 0.13, width: '1' } }}
							label="top 10%"
							labelPlacement="top-right"
							labelXOffset={6}
							labelYOffset={5}
							props={{
								rect: { class: 'pointer-events-none' },
								label: { class: 'fill-accent text-[10px] font-bold uppercase tracking-[0.12em]', stroke: '#0e121b', strokeWidth: 3 }
							}}
						/>
					{/if}
					<AnnotationLine
						y={scatterRef.y}
						label={context.width < NARROW_PLOT ? scatterRef.short : scatterRef.label}
						labelPlacement="top-right"
						labelXOffset={REF_LABEL_INSET}
						labelYOffset={3}
						props={{
							line: { class: 'stroke-ink-dim pointer-events-none [stroke-dasharray:4_3]', strokeWidth: 1 },
							label: { class: 'fill-ink-muted text-[11px]', stroke: '#0e121b', strokeWidth: 3 }
						}}
					/>
				{/snippet}
				{#snippet aboveMarks({ context })}
					{#each layoutNotes(context.xScale, context.yScale, context.width, context.height) as { note, text, ...pos } (note.id)}
						<AnnotationPoint
							x={note.x}
							y={note.y}
							r={note.kind === 'selected' ? 12 : 10}
							label={text}
							labelPlacement="smart"
							labelX={pos.x}
							labelY={pos.y}
							labelGap={3}
							fontSize={11}
							link={{ class: note.kind === 'selected' ? 'stroke-[#ffd166]' : 'stroke-ink-soft', strokeWidth: 1 }}
							props={{
								circle: {
									class: cn('pointer-events-none', note.kind === 'selected' ? 'stroke-[#ffd166]' : 'stroke-ink-soft'),
									strokeWidth: 1.2
								},
								label: {
									class: cn('text-[11px] font-semibold', note.kind === 'selected' ? 'fill-[#ffd166]' : 'fill-ink'),
									stroke: '#0e121b',
									strokeWidth: 3
								}
							}}
						/>
					{/each}
				{/snippet}
				{#snippet marks()}
					<Points seriesKey="default" r={5}>
						{#snippet children({ points })}
							{#each points as pt (pt.data.id)}
								{@const sel = pt.data.id === selected}
								<!-- linked to the map-legend brush: brushed-out streets fade -->
								{@const out = !sel && !inLegend(rampBin(pt.data.metric))}
								<!-- route through selectStreet (not bare `selected =`): it loads
								     the street's geometry and scrolls the detail card into view -->
								<circle
									class="scat-pt cursor-pointer transition-[r,stroke-width,fill-opacity] duration-[120ms] hover:[r:7]"
									cx={pt.x}
									cy={pt.y}
									r={sel ? 8 : out ? 3.5 : 5}
									fill={cScale(pt.data.metric ?? 0)}
									fill-opacity={sel ? 1 : out ? 0.16 : 0.9}
									stroke={sel ? '#ffd166' : '#0b0e14'}
									stroke-opacity={out ? 0.3 : 1}
									stroke-width={sel ? 2 : 0.8}
									data-legend-out={out ? '' : undefined}
									role="button"
									aria-label="{pt.data.label ?? pt.data.name}: {pt.data.n} venues, {fmtMetric(pt.data.metric)}"
									data-street-id={pt.data.id}
									onpointerenter={() => (hoveredId = pt.data.id)}
									onpointerleave={() => {
										if (hoveredId === pt.data.id) hoveredId = null;
									}}
									onclick={() => {
										hoveredId = null;
										selectStreet(pt.data.id);
									}}
								/>
							{/each}
						{/snippet}
					</Points>
				{/snippet}
				{#snippet tooltip({ context })}
					{@const tip = context?.tooltip?.data as ScatterPt | undefined}
					{#if tip}
						{@const strip = familyStrip(tip)}
						{@const stripTotal = strip.reduce((s, [, c]) => s + c, 0)}
						{@const rank = rankById.get(tip.id)}
						{@const ref = scatterRef.y}
						<Tooltip.Root>
							<div class="scat-tip grid w-[220px] gap-1 text-[0.75rem]">
								<div class="flex items-center gap-1.5">
									<span class="h-2.5 w-2.5 flex-none rounded-full" style="background: {cScale(tip.metric ?? 0)}"></span>
									<strong class="truncate text-[0.82rem] text-ink">{tip.label ?? tip.name}</strong>
								</div>
								<span class="truncate text-[0.68rem] text-ink-dim">{boroughLabel(tip.id) || tip.borough}</span>
								<dl class="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
									<dt class="text-ink-dim">{metricName}</dt>
									<dd class="m-0 text-right font-bold tabular-nums text-accent">{fmtMetric(tip.metric)}</dd>
									<dt class="text-ink-dim">rank</dt>
									<dd class="m-0 text-right tabular-nums text-ink-soft">#{rank ?? '—'} of {scoredSorted.length}</dd>
									<dt class="text-ink-dim">venues · kinds</dt>
									<dd class="m-0 text-right tabular-nums text-ink-soft">{tip.n} · {tip.kinds}</dd>
									{#if (tip.length_m ?? 0) > 0}
										<dt class="text-ink-dim">length</dt>
										<dd class="m-0 text-right tabular-nums text-ink-soft">{fmtLength(tip.length_m)}</dd>
									{/if}
								</dl>
								{#if stripTotal > 0}
									<div class="mt-0.5 flex h-2 overflow-hidden rounded-[3px]" aria-hidden="true">
										{#each strip as [f, c] (f)}
											<span class="h-full" style="flex: {c} 0 0; background: {famColor(f)}"></span>
										{/each}
									</div>
									<span class="text-[0.68rem] text-ink-dim">
										{`mostly ${famLabel(strip[0][0])} (${fmtPct(strip[0][1] / stripTotal)})`}{tip.metric == null
											? ''
											: ` · ${tip.metric >= ref ? 'above' : 'below'} the ${metric === 'length' ? 'length expectation' : 'median'}`}
									</span>
								{/if}
							</div>
						</Tooltip.Root>
					{/if}
				{/snippet}
			</ScatterChart>
		</div>
		<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">
			{#if legendBinRange}
				<strong class="text-ink-soft">{legendStreets.length} of {scoredSorted.length} streets</strong> fall inside the colour range brushed on the map legend; the rest are faded.
			{/if}
			The dashed line is {metric === 'length' ? 'a street scoring exactly what its length predicts' : 'the median street'};
			the hatched band is the top 10%. Ringed points call out the #1 street, the street with the
			most venues{selected ? ' and your selection' : ''}.
			Points use the same Viridis ramp as the map for the active metric — raw stays
			log-scaled on the concentration (1 − Simpson = Σp²), the others stay linear with a
			percentile clamp. Under raw Simpson the right side of the plot is crowded and still
			low — more venues does <em>not</em> mean more variety, which is the whole point.
		</p>
	</section>

	<!-- ============================== selected street detail -->
	{#if selectedStreet}
		{@const s = selectedStreet}
		{@const counts = selectedStreetBase
			? countsFor(selectedStreetBase).sort((a, b) => b[1] - a[1])
			: []}
		{@const total = counts.reduce((x, [, v]) => x + v, 0)}
		{@const eff = Math.exp(shannonOf(counts))}
		{@const sumSq = 1 - s.simpson}
		{@const sample = byId.get(s.id)?.sample ?? []}
		{@const lenM = s.length_m ?? 0}
		{@const expected = lengthFit && lenM > 0
			? lengthFit.a + lengthFit.b * Math.log(lenM / 1000)
			: null}
		{@const densityK = lenM > 0 ? s.kinds / (lenM / 100) : null}
		{@const densityN = lenM > 0 ? s.n / (lenM / 100) : null}
		<section class="card detail rounded-2xl border border-line bg-panel p-4 sm:p-5" id="street-map" aria-labelledby="detail-title">
			<h2 id="detail-title" class="mt-0 mb-2.5 text-[1.05rem]">
				{#if isRankable(s)}<span class="rank-badge mr-2 inline-grid place-items-center rounded-lg bg-accent px-2 py-0.5 align-middle text-[0.8rem] text-bg">#{selectedMetricRank || '—'}</span>{/if}
				{s.label ?? s.name}
				<span class="borough ml-2 w-auto flex-none overflow-hidden text-ellipsis whitespace-nowrap text-[0.72rem] font-normal text-ink-dim">{boroughLabel(s.id) || s.borough}</span>
			</h2>

			<!-- dedicated street map: OSM line + every independent venue -->
			<div class="street-map-card mt-3 mb-[18px]">
				<div class="street-map-head mb-2 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1.5">
					<div class="sm-title-wrap">
						<span class="sm-title text-[0.95rem] font-bold">{s.label ?? s.name}</span>
						<span class="sm-borough ml-2 text-[0.72rem] text-ink-dim">{boroughLabel(s.id) || s.borough}</span>
					</div>
					<span class="sm-meta text-[0.75rem] tabular-nums text-ink-muted">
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
					<div
						class="street-map-wrap relative overflow-hidden rounded-xl bg-map"
						data-visible-venues={streetVenueFC.features.length}
					>
						<div
							bind:this={streetMapEl}
							class="street-map-canvas aspect-[800/420] w-full touch-manipulation bg-map"
							role="img"
							aria-label="Map of {s.label ?? s.name}: street line and {mapVenues.length} independent venues"
						></div>
						{#if !streetMapReady}
							<p class={cn('hint absolute inset-0 m-0 grid place-items-center p-4 text-[0.78rem] text-ink-dim pointer-events-none', 'map-loading')}>rendering the street map…</p>
						{/if}
					</div>
				{:else if geoLoading}
					<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">loading street map…</p>
				{:else}
					<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">No OSM line or venue points available for this street.</p>
				{/if}

				{#snippet kindChip(item: { k: string; count: number })}
					<button
						class={cn(
							'chip cursor-pointer rounded-full border border-line-strong bg-panel-2 text-ink-soft',
							fine ? 'px-2 py-1 text-[0.74rem]' : 'px-3 py-1.5 text-[0.78rem]',
							hiddenKinds.includes(item.k) && 'opacity-35 line-through'
						)}
						onclick={() => onLegendClick(item.k)}
						ondblclick={() => onLegendDblClick(item.k)}
						aria-pressed={!hiddenKinds.includes(item.k)}
					>
						<span
							class="fam-dot mr-[5px] inline-block h-[9px] w-[9px] rounded-full align-middle"
							style="background: {kindColor(item.k)}"
						></span>
						{kindLabel(item.k)} · {item.count}
					</button>
				{/snippet}
				{#if mapKinds.length}
					<div
						class={cn('street-legend mt-2.5 flex flex-wrap', fine ? 'gap-x-3 gap-y-1.5' : 'gap-1.5')}
						role="group"
						aria-label={fine ? 'filter venues by cuisine' : 'filter venues by cuisine family'}
						data-hidden-kinds={hiddenKinds.join('|')}
					>
						<button
							class={cn('chip cursor-pointer rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-[0.78rem] text-ink-soft', fine && 'px-2 py-1 text-[0.74rem]', hiddenKinds.length === 0 && 'border-accent text-accent')}
							onclick={() => resetMapKinds()}
						>
							all
						</button>
						{#if fine}
							<!-- specific lens: every cuisine, grouped under its family -->
							{#each mapKindGroups as g (g.fam)}
								<div class="kind-group inline-flex flex-wrap items-center gap-1.5">
									<button
										type="button"
										class={cn(
											'kind-fam cursor-pointer border-0 bg-transparent p-0 text-[0.66rem] uppercase tracking-[0.1em] text-ink-dim hover:text-ink-soft',
											isGroupSolo(g.fam) && 'text-accent'
										)}
										title="show only {g.fam === 'unknown' ? 'venues without a known cuisine' : famLabel(g.fam)}"
										onclick={() => soloMapGroup(g.fam)}
									>
										{g.fam === 'unknown' ? 'unknown' : famLabel(g.fam)}
									</button>
									{#each g.kinds as item (item.k)}
										{@render kindChip(item)}
									{/each}
								</div>
							{/each}
						{:else}
							{#each mapKinds as item (item.k)}
								{@render kindChip(item)}
							{/each}
						{/if}
					</div>
				{/if}
				<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">
					Click a {fine ? 'cuisine' : 'family'} to hide/show it; double-click to show only that
					one{fine ? '; click a family name to show just that family. Cuisines share their family’s hue, in lighter and darker shades' : ''}. Every
					independent venue on the street (chains excluded, matching the index). FHRS
					geocodes are postcode centroids, so coincident dots are nudged apart for display.
				</p>
			</div>

			{#if isRankable(s)}
				<div class="score-row my-3 flex flex-wrap items-center gap-5">
					<div class="score-big">
						<span class="num text-[3.4rem] font-extrabold leading-none text-accent">{metricNum(s.metric ?? null)}</span>
						<span class="of block text-[0.75rem] text-ink-dim">{metricUnit()}</span>
					</div>
					<p class="plain m-0 min-w-[240px] flex-1 text-ink-soft">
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
						{:else if metric === 'rarity' && s.metric != null}
							<strong>{s.metric.toFixed(1)} rarity-weighted kinds</strong> — an effective count
							where rarer cuisines weigh more than common ones
						{:else}
							That's {s.simpson > areaMedian ? 'well above' : 'around'} the area's median
							street ({areaMedian.toFixed(2)}).
						{/if}
					</p>
				</div>

				<div class="stat-grid mt-2.5 mb-[18px] grid grid-cols-2 gap-2 sm:grid-cols-4">
					<div class="stat rounded-[10px] bg-panel-2 p-2.5 text-center"><span class="v block text-[1.15rem] font-bold">{s.n}</span><span class="k text-[0.68rem] text-ink-dim">venues scored</span></div>
					<div class="stat rounded-[10px] bg-panel-2 p-2.5 text-center"><span class="v block text-[1.15rem] font-bold">{s.kinds}</span><span class="k text-[0.68rem] text-ink-dim">cuisine kinds</span></div>
					<div class="stat rounded-[10px] bg-panel-2 p-2.5 text-center"><span class="v block text-[1.15rem] font-bold">{eff.toFixed(1)}</span><span class="k text-[0.68rem] text-ink-dim">effective kinds*</span></div>
					<div class="stat rounded-[10px] bg-panel-2 p-2.5 text-center"><span class="v block text-[1.15rem] font-bold">#{selectedMetricRank || '—'}</span><span class="k text-[0.68rem] text-ink-dim">rank in area</span></div>
					<div class="stat rounded-[10px] bg-panel-2 p-2.5 text-center">
						<span class="v block text-[1.15rem] font-bold">{lenM >= 1000 ? `${(lenM / 1000).toFixed(1)}km` : `${Math.round(lenM)}m`}</span>
						<span class="k text-[0.68rem] text-ink-dim">street length</span>
					</div>
					<div class="stat rounded-[10px] bg-panel-2 p-2.5 text-center">
						<span class="v block text-[1.15rem] font-bold">{densityK == null ? '—' : densityK.toFixed(1)}</span>
						<span class="k text-[0.68rem] text-ink-dim">kinds / 100 m</span>
					</div>
					<div class="stat rounded-[10px] bg-panel-2 p-2.5 text-center">
						<span class="v block text-[1.15rem] font-bold">{densityN == null ? '—' : densityN.toFixed(1)}</span>
						<span class="k text-[0.68rem] text-ink-dim">venues / 100 m</span>
					</div>
				</div>

				<h3 class="mt-4 mb-2 text-[0.72rem] uppercase tracking-[0.14em] text-ink-dim">The mix</h3>
				{@const mixRoot = mixHierarchy(counts, fine)}
				{@const lead = counts[0]}
				<p class="hint mt-0 mb-2 text-[0.78rem] text-ink-dim">
					all {counts.length} {fine ? 'cuisines, grouped by family' : 'families'} · each tile's area is its share of
					the {total} venues · hover for details · click a tile to list its venues below
				</p>
				<div
					class="mix-treemap h-[240px] text-ink-muted sm:h-[260px]"
					role="group"
					aria-label="Treemap of {counts.length} cuisines on {s.label ?? s.name}: {counts
						.slice(0, 4)
						.map(([l, c]) => `${fineLabel(l)} ${c}`)
						.join(', ')}{counts.length > 4 ? ', …' : ''}"
				>
					<Chart tooltipContext={{ mode: 'manual' }}>
						{#snippet children({ context })}
							<Svg>
								<Treemap
									hierarchy={mixRoot}
									paddingInner={(node) => (node.depth === 0 ? 3 : 1.5)}
								>
									{#snippet children({ nodes })}
										{#each nodes.filter((n) => !n.children) as tile (tile.data.name)}
											{@const w = tile.x1 - tile.x0}
											{@const h = tile.y1 - tile.y0}
											{@const color = tileColor(tile.data)}
											{@const ink = inkOn(color)}
											{@const name = fitLabel(fineLabel(tile.data.name), w - 10)}
											{@const share = (tile.value ?? 0) / Math.max(total, 1)}
											{@const key = tileKey(tile.data)}
											{@const picked = mixPick === key}
											<Group
												x={tile.x0}
												y={tile.y0}
												class="mix-tile cursor-pointer outline-none"
												role="button"
												tabindex={0}
												aria-pressed={picked}
												aria-label="{fineLabel(tile.data.name)}: {tile.value} of {total} venues — {picked ? 'show the sample again' : 'list these venues'}"
												data-tile-key={key}
												onclick={() => pickTile(key)}
												onkeydown={(e: KeyboardEvent) => {
													if (e.key === 'Enter' || e.key === ' ') {
														e.preventDefault();
														pickTile(key);
													}
												}}
												onpointermove={(e: PointerEvent) => {
													mixHover = tile.data.name;
													context.tooltip.show(e, tile);
												}}
												onpointerdown={(e: PointerEvent) => {
													mixHover = tile.data.name;
													context.tooltip.show(e, tile);
												}}
												onpointerleave={() => {
													mixHover = null;
													context.tooltip.hide();
												}}
											>
												<Rect
													width={w}
													height={h}
													rx={3}
													fill={color}
													fillOpacity={mixPick
														? picked
															? 1
															: mixHover === tile.data.name
																? 0.7
																: 0.35
														: mixHover && mixHover !== tile.data.name
															? 0.55
															: 1}
													stroke={picked ? '#fde725' : mixHover === tile.data.name ? '#f4f6fb' : 'none'}
													strokeWidth={picked ? 2.5 : 1.5}
													class="[.mix-tile:focus-visible_&]:stroke-accent [.mix-tile:focus-visible_&]:[stroke-width:2.5]"
												/>
												{#if name && h >= 18}
													<Text
														x={6}
														y={5}
														value={name}
														verticalAnchor="start"
														fill={ink}
														class="pointer-events-none text-[11px] font-semibold"
													/>
													{#if h >= 34 && w >= 34}
														<Text
															x={6}
															y={19}
															value={w >= 64 ? `${tile.value} · ${fmtPct(share)}` : String(tile.value)}
															verticalAnchor="start"
															fill={ink}
															fillOpacity={0.8}
															class="pointer-events-none text-[11px] tabular-nums"
														/>
													{/if}
												{/if}
											</Group>
										{/each}
									{/snippet}
								</Treemap>
							</Svg>
							<Tooltip.Root>
								{#snippet children({ data })}
									{@const t = data as MixTile}
									{#if t?.data}
										{@const share = (t.value ?? 0) / Math.max(total, 1)}
										{@const sq = share ** 2}
										<div class="grid w-[210px] gap-0.5 text-[0.75rem]">
											<div class="flex items-center gap-1.5">
												<span class="h-2.5 w-2.5 flex-none rounded-full" style="background: {tileColor(t.data)}"></span>
												<strong class="text-ink">{fineLabel(t.data.name)}</strong>
											</div>
											{#if fine && t.data.fam !== t.data.name}
												<span class="text-[0.68rem] text-ink-dim">{famLabel(t.data.fam)} family</span>
											{/if}
											<span class="text-ink-soft">{t.value} of {total} venues · {fmtPct(share)}</span>
											<span class="text-ink-dim">
												share² = {sq.toFixed(3)} — {fmtPct(sq / Math.max(sumSq, 1e-9))} of the street's
												Σp² ({sumSq.toFixed(3)}), the part that pulls the index down
											</span>
										</div>
									{/if}
								{/snippet}
							</Tooltip.Root>
						{/snippet}
					</Chart>
				</div>
				{#if lead && counts.length > 1}
					{@const leadShare = lead[1] / Math.max(total, 1)}
					<p class="hint mt-1.5 mb-0 text-[0.78rem] text-ink-dim">
						In a perfectly even mix all {counts.length} tiles would be the same size
						({fmtPct(1 / counts.length)} each). <strong class="text-ink-soft">{fineLabel(lead[0])}</strong>
						takes {fmtPct(leadShare)} of the area but {fmtPct(leadShare ** 2 / Math.max(sumSq, 1e-9))} of
						Σp² — squaring is why one dominant cuisine drags the index down.
					</p>
				{/if}

				<h3 class="mt-4 mb-2 text-[0.72rem] uppercase tracking-[0.14em] text-ink-dim">A taste of the street</h3>
				{#if mixPick}
					<p class="hint venues-picked mt-0 mb-2 text-[0.78rem] text-ink-dim" aria-live="polite">
						<span class="mr-1 inline-block h-2.5 w-2.5 rounded-full align-middle" style="background: {kindColor(mixPick)}"></span>
						<strong class="text-ink-soft">{pickVenues.length === 1 ? `the only ${kindLabel(mixPick)} venue` : `all ${pickVenues.length} ${kindLabel(mixPick)} venues`}</strong>
						on {s.label ?? s.name}{geoLoading ? ' (loading…)' : ''} — also the only dots on the street map ·
						<button type="button" class="venues-back cursor-pointer border-0 bg-transparent p-0 text-accent underline underline-offset-2" onclick={clearPick}>back to the sample</button>
					</p>
				{:else}
					<p class="hint mt-0 mb-2 text-[0.78rem] text-ink-dim">
						{sample.length} of {s.n} venues, picked to show the range · click a tile above to list every venue of one {fine ? 'cuisine' : 'family'}
					</p>
				{/if}
				<ul class="venues m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(230px,1fr))] gap-x-3.5 gap-y-1.5 p-0">
					{#each mixPick ? pickVenues : sample as v, i (`${v.name}#${i}`)}
						<li class="flex items-baseline gap-2 rounded-lg bg-panel-2 px-2 py-[5px] text-[0.82rem]">
							<span class="dot h-2.5 w-2.5 flex-none self-center rounded-full" style="background: {kindColor(venueKind(v))}"></span>
							<span class="vname flex-1 overflow-hidden text-ellipsis whitespace-nowrap">{v.name}</span>
							<span class="vfam flex-none text-[0.7rem] uppercase tracking-[0.06em] text-ink-dim">{fineLabel(v.specific || v.family || '')}</span>
							{#if v.cuisine_source === 'fsq'}
								<span class="vsrc flex-none rounded-[4px] border border-[#1e3a4a] px-1 py-px text-[0.58rem] font-bold tracking-[0.08em] text-accent-2" title="Cuisine inferred from Foursquare OS Places">FSQ</span>
							{/if}
						</li>
					{/each}
				</ul>

				<details class="math mt-3.5 text-[0.85rem] text-ink-muted">
					<summary class="cursor-pointer text-ink-soft">where the number comes from</summary>
					<p>
						<code>D = 1 − Σ (share)²</code> — for {s.label ?? s.name}, the squared shares sum to
						<strong>{sumSq.toFixed(3)}</strong>, so D = 1 − {sumSq.toFixed(3)} = <strong>{s.simpson.toFixed(3)}</strong>.
						Squaring is what makes one dominant cuisine weigh so heavily.
					</p>
					<p class="footnote text-[0.75rem] text-ink-dim">* effective kinds = e<sup>Shannon</sup>: how many
						equal-sized cuisines would give the same diversity ({s.shannon.toFixed(2)}).</p>
				</details>
			{:else}
				<p class="note mt-3.5 mb-0 rounded-[10px] border border-line-strong bg-elevated px-3 py-2.5 text-[0.85rem] text-ink-soft">
					{#if s.n >= MIN_N}
						At {Math.round(lenM)} m this street is shorter than {Math.round(MIN_LENGTH_M)} m — too small to be a real street, so it isn't ranked.
					{:else}
						Only {s.n} scored venue{s.n === 1 ? '' : 's'} — below the {MIN_N}-venue threshold,
						so this street isn't ranked.
					{/if}
					The map above still shows every independent venue.
				</p>
				{#if s.n >= 2}
					<div class="score-row my-3 flex flex-wrap items-center gap-5">
						<div class="score-big">
							<span class="num text-[3.4rem] font-extrabold leading-none text-accent">{s.simpson.toFixed(2)}</span>
							<span class="of block text-[0.75rem] text-ink-dim">raw Simpson (unranked)</span>
						</div>
						<p class="plain m-0 min-w-[240px] flex-1 text-ink-soft">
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
	<section class="card rounded-2xl border border-line bg-panel p-4 sm:p-5" aria-labelledby="board-title">
		<h2 id="board-title" class="mt-0 mb-2.5 text-[1.05rem]">
			{metric === 'length'
				? 'Most diverse for their length'
				: metric === 'density'
					? 'Most cuisine kinds per 100 m'
					: metric === 'rarity'
						? 'Most unusually mixed streets'
						: 'Most diverse streets'}
		</h2>
		<p class="hint mt-0 mb-2 flex items-center gap-1.5 text-[0.78rem] text-ink-dim">
			<span class="relative inline-block h-2 w-7 overflow-hidden rounded-[4px] bg-[#5ec962]" aria-hidden="true"><span class="absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 bg-bg"></span></span>
			tick =
			{metric === 'length' ? 'exactly as expected for the length (1×)' : `the median street (${fmtMetric(areaMedian)})`}
		</p>
		<ol class="board m-0 grid list-none gap-1 p-0">
			{#each leaderboard as p (p.id)}
				{@const mv = p.metric ?? 0}
				{@const barPct = boardPct(mv)}
				{@const refPct = boardPct(metric === 'length' ? 1 : areaMedian)}
				<li>
					<button class={cn('row flex w-full cursor-pointer items-center gap-2.5 rounded-[10px] border border-transparent bg-transparent px-2.5 py-2 text-left text-inherit hover:bg-panel-3', selected === p.id && 'border-accent')} onclick={() => { selected = p.id; document.getElementById('detail-title')?.scrollIntoView({ behavior: 'smooth' }); }}>
						<span class="rank w-5 text-[0.8rem] text-ink-dim">{leaderboard.indexOf(p) + 1}</span>
						<span class="name w-[110px] flex-none overflow-hidden text-ellipsis whitespace-nowrap sm:w-[150px]">{p.label ?? p.name}</span>
						<span class="borough hidden w-[110px] flex-none overflow-hidden text-ellipsis whitespace-nowrap text-[0.72rem] font-normal text-ink-dim sm:block">{boroughLabel(p.id) || p.borough}</span>
						<span class="mini-track relative h-2 flex-1 overflow-hidden rounded-[4px] bg-panel-2"><span class="mini-bar block h-full" style="width: {barPct}%; background: {cScale(mv)}"></span><span class="mini-ref absolute inset-y-0 w-0.5 -translate-x-1/2 bg-bg" style="left: {refPct}%" aria-hidden="true"></span></span>
						<span class="d w-[68px] whitespace-nowrap text-right text-[0.82rem] font-bold tabular-nums text-accent">{fmtMetric(p.metric)}</span>
					</button>
				</li>
			{/each}
		</ol>
	</section>

	<!-- ============================== method -->
	<section class="card method rounded-2xl border border-line bg-panel p-4 sm:p-5">
		<h2 class="mt-0 mb-2.5 text-[1.05rem]">How this was measured</h2>
		<ul class="m-0 grid gap-2 pl-[18px] text-[0.88rem] text-ink-muted">
			<li><strong>Venues</strong> come from the Food Standards Agency's FHRS open data (hygiene-rated food businesses), enriched with OpenStreetMap cuisine tags and Foursquare OS Places categories where venues match.</li>
			<li><strong>Cuisines</strong> are grouped into {families.length} broad families; streets need at least {MIN_N} venues and a length of at least {Math.round(MIN_LENGTH_M)} m to be scored.</li>
			<li><strong>Independents only:</strong> {dataStats.venuesChains} chain venues (Pret, Costa, McDonald's, Greggs…) are excluded — we're scoring independent food scenes. A venue counts as a chain if its brand is a known UK multi-site name, or the same name appears 3+ times in the area.</li>
			<li><strong>Coverage:</strong> {Math.round(dataStats.coverage * 100)}% of {dataStats.venuesTotal} independent venues in {area} could be assigned a cuisine ({dataStats.venuesScored} scored); {dataStats.cuisineFromFsq} of those cuisines were filled from Foursquare OS Places.</li>
			<li><strong>Strengths of the index:</strong> it captures variety <em>and</em> balance — a street of 37 Italians + 3 others scores 0.14, an even six-way mix scores 0.83.</li>
			<li><strong>Length normalisation:</strong> street lengths are OSM way lengths inside {area} (boundary-truncated, with cross-borough streets aggregated by name). The Simpson index is a pairwise probability, so it is only weakly length-dependent: over rankable streets with a known length (and at least {MIN_N} venues), corr(Simpson, log length) ≈ 0.27, corr(cuisine kinds, log length) ≈ 0.48 and corr(kinds, log n) ≈ 0.89. The real length/sampling effect is on <em>richness</em>, which is why we also show a length-adjusted Simpson (score ÷ the OLS-expected score for that length) and a per-100 m richness density.</li>
			<li><strong>Rarity weighting:</strong> each cuisine also carries a city-wide surprise weight in bits (log2 of 1 ÷ its share among the 17,235 scored independents, capped so cuisines with ≤10 venues city-wide can't dominate — 29 of 120 fine labels hit the cap). The rarity score is an effective cuisine count (the same Simpson maths) with rare cuisines weighted above common ones, computed separately for broad families and fine labels (the two scales are not comparable); everyday families like cafe/coffee automatically count less, and venues whose specific cuisine couldn't be resolved count as average (weight 1). Example: an even &#123;italian, japanese, turkish, lebanese, cafe&#125; street scores 4.4, while an even &#123;uyghur, afghan, laotian, polish, brazilian&#125; street scores 9.3 — same Simpson (0.8), same venue count. The score is nearly length-neutral (corr with log length ≈ 0.12 vs 0.27 for raw Simpson).</li>
		</ul>
		<p class="footnote text-[0.75rem] text-ink-dim">
			Data: © Food Standards Agency (OGL) · © OpenStreetMap contributors (ODbL) · © Foursquare (Apache 2.0).
			Full methodology in the project's <code>openwiki/</code> knowledge bundle.
		</p>
	</section>
	{/if}

	<!-- ============================== data, licences & privacy -->
	<section class="card licences rounded-2xl border border-line bg-panel p-4 sm:p-5" aria-labelledby="licences-title">
		<h2 id="licences-title" class="mt-0 mb-2.5 text-[1.05rem]">Data, licences &amp; privacy</h2>
		<ul class="m-0 grid gap-1.5 pl-[18px] text-[0.76rem] text-ink-muted">
			<li>
				Map data © OpenStreetMap contributors, available under the
				<a class="text-accent" href="https://opendatacommons.org/licenses/odbl/1-0/" target="_blank" rel="noopener noreferrer">Open Database License (ODbL)</a>.
				See <a class="text-accent" href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">openstreetmap.org/copyright</a>.
			</li>
			<li>
				Contains public sector information licensed under the
				<a class="text-accent" href="https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/" target="_blank" rel="noopener noreferrer">Open Government Licence v3.0</a>.
				Food hygiene rating data © Food Standards Agency and participating local authorities.
				See <a class="text-accent" href="https://ratings.food.gov.uk/terms-and-conditions" target="_blank" rel="noopener noreferrer">ratings.food.gov.uk terms</a>; ratings are as of each business's inspection date.
			</li>
			<li>
				Basemap:
				<a class="text-accent" href="https://openfreemap.org/" target="_blank" rel="noopener noreferrer">OpenFreeMap</a> © OpenMapTiles Data from OpenStreetMap.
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
