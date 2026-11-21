<script lang="ts">
	import { geoMercator, geoPath as d3GeoPath } from 'd3-geo';
	import { scaleSequential } from 'd3-scale';
	import { interpolateViridis } from 'd3-scale-chromatic';
	import type { Feature, FeatureCollection } from 'geojson';

	import raw from '#lib/data/streets_islington.json';

	type PolyProps = {
		name: string;
		n: number;
		kinds: number;
		simpson: number;
		shannon: number;
		mix: Record<string, number>;
		mix_fine: Record<string, number>;
		rank: number;
		sample: { name: string; family: string; specific: string | null; source: string }[];
	};
	type Street = Feature<{ type: 'Polygon'; coordinates: number[][][] }, PolyProps>;

	const bundle = raw as unknown as {
		area: string;
		stats: { venuesTotal: number; venuesScored: number; coverage: number };
		families: string[];
		familiesFine: Record<string, string>;
		features: Street[];
	};
	const allStreets = bundle.features;
	const families = bundle.families;
	const familiesFine = bundle.familiesFine;
	/** which family a fine label rolls up into (family-level labels map to themselves) */
	const famOf = (label: string) => familiesFine[label] ?? label;

	// granularity: score against broad families or finest known cuisines
	let fine = $state(false);
	const area = bundle.area;
	const dataStats = bundle.stats;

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
	let active = $state<string[]>([...families]);

	// multiple OSM ways share a street name — one stats entry per street
	const byName = new Map<string, PolyProps>();
	for (const f of allStreets) {
		const p = f.properties;
		if (!byName.has(p.name) || p.n > (byName.get(p.name) as PolyProps).n) byName.set(p.name, p);
	}
	const ranked = [...byName.values()]
		.filter((p) => p.n >= 6 && p.mix)
		.sort((a, b) => b.simpson - a.simpson);

	function countsFor(p: PolyProps): [string, number][] {
		const mix = fine ? p.mix_fine : p.mix;
		return Object.entries(mix).filter(([label]) => active.includes(famOf(label)));
	}
	function recompute(p: PolyProps): PolyProps {
		const counts = countsFor(p);
		const { d, n } = simpsonOf(counts);
		return { ...p, n, simpson: Math.max(0, d), kinds: counts.length };
	}

	const leaderboard = $derived(
		ranked.map(recompute).sort((a, b) => b.simpson - a.simpson).slice(0, 10)
	);
	let selected = $state<string | null>(null);
	const selectedStreet = $derived.by(() => {
		const name = selected ?? leaderboard[0]?.name;
		if (!name) return null;
		const base = byName.get(name);
		return base ? recompute(base) : null;
	});
	const selectedStreetBase = $derived(
		selected ? byName.get(selected) : byName.get(leaderboard[0]?.name ?? '')
	);

	const cScale = scaleSequential(interpolateViridis).domain([0, 1]);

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

	let mapEl = $state<HTMLDivElement | null>(null);
	let mapW = $state(0);
	let mapH = $state(0);

	const mapFC = $derived({
		type: 'FeatureCollection' as const,
		features: allStreets.map((f) => ({ ...f, properties: recompute(f.properties) }))
	});

	const projection = $derived.by(() => {
		if (!mapW || !mapH || !mapFC.features.length) return null;
		return geoMercator().fitExtent(
			[
				[10, 10],
				[mapW - 10, mapH - 10]
			],
			mapFC
		);
	});
	const pathGen = $derived(projection ? d3GeoPath(projection) : null);
	const mapPaths = $derived.by(() => {
		if (!pathGen) return [];
		return mapFC.features.map((f) => ({
			d: pathGen(f) ?? '',
			p: f.properties,
			centroid: pathGen.centroid(f)
		}));
	});

	let hovered = $state<string | null>(null);
	let tooltipPos = $state<{ x: number; y: number } | null>(null);

	function tap(e: PointerEvent, name: string) {
		if (e.pointerType === 'mouse') return; // mouse uses hover; tap for touch
		selected = selected === name ? null : name;
	}
	function hover(e: PointerEvent, name: string) {
		if (e.pointerType !== 'mouse') return;
		hovered = name;
		const svg = (e.currentTarget as SVGPathElement).ownerSVGElement;
		if (!svg) return;
		const r = svg.getBoundingClientRect();
		tooltipPos = { x: e.clientX - r.left, y: e.clientY - r.top };
	}

	const MIN_N = 6;
	const areaMedian = $derived.by(() => {
		const ds = ranked.map((p) => recompute(p).simpson).sort((a, b) => a - b);
		return ds.length ? ds[Math.floor(ds.length / 2)] : 0;
	});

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
	<title>diverse-streets — which Islington street has the most diverse food scene?</title>
	<meta
		name="description"
		content="Measuring cuisine diversity on London streets with the Simpson index. Data: FSA FHRS open data + OpenStreetMap. Finsbury Park proof of concept."
	/>
	<meta name="viewport" content="width=device-width, initial-scale=1" />
</svelte:head>

<div class="page">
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
			<span class="chip big">best: {leaderboard[0]?.name ?? '—'} ({leaderboard[0]?.simpson.toFixed(2) ?? '—'})</span>
		</div>
	</header>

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
	</section>

	<!-- ============================== map -->
	<section class="card" aria-labelledby="map-title">
		<div class="sec-head">
			<h2 id="map-title">The map</h2>
			<p class="hint">tap a street for its full breakdown{active.length < families.length ? ' · scores reflect your active cuisines' : ''}</p>
		</div>
		<div class="legend" aria-hidden="true">
			<span class="word">one kind of place</span>
			<div
				class="ramp"
				style="background: linear-gradient(to right, #440154, #3b528b, #21918c, #5ec962, #fde725)"
			></div>
			<span class="word">very mixed</span>
		</div>
		<div class="map" bind:this={mapEl} bind:clientWidth={mapW} bind:clientHeight={mapH}>
			{#if pathGen}
				<svg
					width={mapW}
					height={mapH}
					viewBox="0 0 {mapW} {mapH}"
					role="img"
					aria-label="Map of streets coloured by cuisine diversity"
				>
					{#each mapPaths as m, i (i)}
						<path
							d={m.d}
							fill={m.p.n >= MIN_N ? cScale(m.p.simpson) : '#20293a'}
							fill-opacity={m.p.n >= MIN_N ? 0.95 : 0.5}
							stroke={m.p.name === selected ? '#ffd166' : '#0b0e14'}
							stroke-width={m.p.name === selected ? 2 : 0.4}
							class="street"
							class:live={m.p.n >= MIN_N}
							role="button"
							tabindex="-1"
							aria-label="{m.p.name}: {m.p.n >= MIN_N ? `diversity ${m.p.simpson.toFixed(2)} from ${m.p.n} venues` : 'not enough venues scored'}"
							onpointerenter={(e) => hover(e, m.p.name)}
							onpointerleave={() => { hovered = null; tooltipPos = null; }}
							onpointerdown={(e) => tap(e, m.p.name)}
							onclick={() => { if (matchMedia('(pointer: fine)').matches) selected = m.p.name; }}
							onkeydown={(e) => {
								if (e.key === 'Enter' || e.key === ' ') {
									e.preventDefault();
									selected = selected === m.p.name ? null : m.p.name;
								}
							}}
						/>
					{/each}
					{#each leaderboard.slice(0, 3) as p (p.name)}
						{@const c = mapPaths.find((m) => m.p.name === p.name)?.centroid}
						{#if c}
							<text x={c[0]} y={c[1] - 6} class="map-label">{p.name}</text>
						{/if}
					{/each}
				</svg>
				{#if hovered && tooltipPos}
					{@const p = byName.get(hovered)}
					{#if p}
						<div class="tip" style="left: {tooltipPos.x}px; top: {tooltipPos.y}px">
							<strong>{p.name}</strong>
							{#if p.n >= MIN_N}
								{p.simpson.toFixed(2)} · {p.n} venues · {p.kinds} kinds
							{:else}
								only {p.n} venues — below the {MIN_N}-venue threshold
							{/if}
						</div>
					{/if}
				{/if}
			{:else}
				<p class="hint">measuring the map…</p>
			{/if}
		</div>
		<p class="hint">
			Dimmed streets have fewer than {MIN_N} venues — too small a sample to score honestly.
		</p>
	</section>

	<!-- ============================== selected street detail -->
	{#if selectedStreet}
		{@const s = selectedStreet}
		{@const counts = countsFor(selectedStreetBase as PolyProps).sort((a, b) => b[1] - a[1])}
		{@const total = counts.reduce((x, [, v]) => x + v, 0)}
		{@const shown = counts.slice(0, fine ? 10 : 8)}
		{@const restSum = counts.slice(fine ? 10 : 8).reduce((x, [, v]) => x + v, 0)}
		{@const eff = Math.exp(shannonOf(counts))}
		{@const sumSq = 1 - s.simpson}
		{@const sample = byName.get(s.name)?.sample ?? []}
		<section class="card detail" aria-labelledby="detail-title">
			<h2 id="detail-title">
				<span class="rank-badge">#{s.rank || '—'}</span>
				{s.name}
			</h2>
			<div class="score-row">
				<div class="score-big">
					<span class="num">{s.simpson.toFixed(2)}</span>
					<span class="of">/ 1.00 Simpson index</span>
				</div>
				<p class="plain">
					Pick two venues at random on {s.name}: about
					<strong>{fmtPct(s.simpson)}</strong> of the time they serve
					<strong>different</strong> cuisines. That's{' '}
					{s.simpson > areaMedian ? 'well above' : 'around'} the area's median street
					({areaMedian.toFixed(2)}).
				</p>
			</div>

			<div class="stat-grid">
				<div class="stat"><span class="v">{s.n}</span><span class="k">venues scored</span></div>
				<div class="stat"><span class="v">{s.kinds}</span><span class="k">cuisine kinds</span></div>
				<div class="stat"><span class="v">{eff.toFixed(1)}</span><span class="k">effective kinds*</span></div>
				<div class="stat"><span class="v">#{s.rank || '—'}</span><span class="k">rank in area</span></div>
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
				{#each sample as v (v.name)}
					<li>
						<span class="dot" style="background: {famColor(v.family)}"></span>
						<span class="vname">{v.name}</span>
						<span class="vfam">{famLabel(v.specific || v.family)}</span>
					</li>
				{/each}
			</ul>

			<details class="math">
				<summary>where the number comes from</summary>
				<p>
					<code>D = 1 − Σ (share)²</code> — for {s.name}, the squared shares sum to
					<strong>{sumSq.toFixed(3)}</strong>, so D = 1 − {sumSq.toFixed(3)} = <strong>{s.simpson.toFixed(3)}</strong>.
					Squaring is what makes one dominant cuisine weigh so heavily.
				</p>
				<p class="footnote">* effective kinds = e<sup>Shannon</sup>: how many
					equal-sized cuisines would give the same diversity ({s.shannon.toFixed(2)}).</p>
			</details>
		</section>
	{/if}

	<!-- ============================== leaderboard -->
	<section class="card" aria-labelledby="board-title">
		<h2 id="board-title">Most diverse streets</h2>
		<ol class="board">
			{#each leaderboard as p (p.name)}
				<li>
					<button class="row" class:sel={selected === p.name} onclick={() => { selected = p.name; document.getElementById('detail-title')?.scrollIntoView({ behavior: 'smooth' }); }}>
						<span class="rank">{leaderboard.indexOf(p) + 1}</span>
						<span class="name">{p.name}</span>
						<span class="mini-track"><span class="mini-bar" style="width: {p.simpson * 100}%; background: {cScale(p.simpson)}"></span></span>
						<span class="d">{p.simpson.toFixed(2)}</span>
					</button>
				</li>
			{/each}
		</ol>
	</section>

	<!-- ============================== method -->
	<section class="card method">
		<h2>How this was measured</h2>
		<ul>
			<li><strong>Venues</strong> come from the Food Standards Agency's FHRS open data (hygiene-rated food businesses), enriched with OpenStreetMap cuisine tags where venues match.</li>
			<li><strong>Cuisines</strong> are grouped into {families.length} broad families; streets need at least {MIN_N} venues to be scored.</li>
			<li><strong>Coverage:</strong> {Math.round(dataStats.coverage * 100)}% of {dataStats.venuesTotal} venues in {area} could be assigned a cuisine ({dataStats.venuesScored} scored) — the map's main limitation, and the next thing to improve (Foursquare/Overture backfill).</li>
			<li><strong>Strengths of the index:</strong> it captures variety <em>and</em> balance — a street of 37 Italians + 3 others scores 0.14, an even six-way mix scores 0.83.</li>
		</ul>
		<p class="footnote">
			Data: © Food Standards Agency (OGL) · © OpenStreetMap contributors (ODbL).
			Full methodology in the project's <code>openwiki/</code> knowledge bundle.
		</p>
	</section>
</div>

<style>
	:global(html) {
		background: #0b0e14;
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
	}
	.street {
		cursor: pointer;
		transition: fill-opacity 120ms;
	}
	.street:hover {
		stroke-width: 1.4;
	}
	.map-label {
		fill: #e8eaf0;
		font-size: 11px;
		paint-order: stroke;
		stroke: #0b0e14;
		stroke-width: 3px;
		pointer-events: none;
	}
	.tip {
		position: absolute;
		transform: translate(12px, -110%);
		background: #1a2030;
		border: 1px solid #2c3444;
		border-radius: 10px;
		padding: 8px 10px;
		font-size: 0.8rem;
		pointer-events: none;
		white-space: nowrap;
		z-index: 3;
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
		width: 44px;
		text-align: right;
		font-variant-numeric: tabular-nums;
		color: #fde725;
		font-weight: 700;
	}
	.method ul {
		margin: 0;
		padding-left: 18px;
		color: #aab2c5;
		font-size: 0.88rem;
		display: grid;
		gap: 8px;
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
		.stat-grid {
			grid-template-columns: repeat(2, 1fr);
		}
		.name {
			width: 110px;
		}
		.bar-row {
			grid-template-columns: minmax(90px, 120px) 1fr 30px;
		}
	}
</style>
