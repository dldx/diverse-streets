<script lang="ts">
	import { geoMercator } from 'd3-geo';
	import { scaleSequential } from 'd3-scale';
	import { interpolateViridis } from 'd3-scale-chromatic';
	import {
		Chart,
		GeoPath,
		Light,
		Tooltip,
		WebGL,
		perspective
	} from '@layerchart/webgl';

	import raw from '#lib/data/streets.json';
	import type { Feature, FeatureCollection } from 'geojson';
	type PolyProps = {
		name: string;
		n: number;
		kinds: number;
		simpson: number;
		shannon: number;
		mix: Record<string, number>;
		rank: number;
	};
	type Street = Feature<{ type: 'Polygon'; coordinates: number[][][] }, PolyProps>;
	type Streets = FeatureCollection<{ type: 'Polygon'; coordinates: number[][][] }, PolyProps>;
	const allStreets = (raw as { families: string[]; features: Street[] }).features;
	const families = (raw as { families: string[] }).families;

	// --- cuisine toggles: recompute Simpson client-side, heights/fills animate via `motion`
	let active = $state<string[]>([...families]);
	// multiple OSM ways share a street name — dedupe to one leaderboard entry per street
	const byName = new Map(allStreets.map((f) => [f.properties.name, f.properties]));
	const ranked = [...byName.values()]
		.filter((p) => p.n >= 6 && p.mix)
		.sort((a, b) => b.simpson - a.simpson);

	function recompute(p: PolyProps): PolyProps {
		const counts = Object.entries(p.mix).filter(([k]) => active.includes(k));
		const n = counts.reduce((s, [, v]) => s + v, 0);
		if (n < 2) return { ...p, n, simpson: 0 };
		const simpson = 1 - counts.reduce((s, [, v]) => s + (v / n) ** 2, 0);
		return { ...p, n, simpson: Math.max(0, simpson) };
	}
	// features with recomputed stats (viewed through the active-families lens)
	// NOTE: GeoPath/fitGeojson need a FeatureCollection, not a bare array of features
	const streets = $derived({
		type: 'FeatureCollection' as const,
		features: allStreets.map((f) => ({ ...f, properties: recompute(f.properties) }))
	} as Streets);
	const leaderboard = $derived(
		ranked
			.map((p) => recompute(p))
			.sort((a, b) => b.simpson - a.simpson)
			.slice(0, 10)
	);
	let selected = $state<string | null>(null);
	const selectedFeature = $derived(
		selected ? streets.features.find((f) => f.properties.name === selected) : null
	);

	const cScale = scaleSequential(interpolateViridis).domain([0, 1]);

	// camera state kept in step with drags (per the WebGL guide)
	let rotate = $state(-42);
	let tilt = $state(55);
	let dragging = $state(false);

	const WORDS = ['one kind of place', 'very mixed'];
</script>

<svelte:head>
	<title>diverse-streets — the diversity skyline</title>
	<meta
		name="description"
		content="London's streets as a 3D skyline of cuisine diversity (Simpson index). Data: FSA FHRS + OpenStreetMap."
	/>
</svelte:head>

<div class="app">
	<aside class="panel">
		<h1>the diversity skyline</h1>
		<p class="tagline">
			Height &amp; colour = <strong>Simpson index</strong> — the chance two venues
			picked at random on a street serve different cuisines.
		</p>

		<div class="legend">
			<span class="word">{WORDS[0]}</span>
			<div
				class="ramp"
				style="background: linear-gradient(to right, #440154, #3b528b, #21918c, #5ec962, #fde725)"
			></div>
			<span class="word">{WORDS[1]}</span>
		</div>

		<h2>cuisines in the mix</h2>
		<div class="toggles">
			{#each families as f (f)}
				<button
					class="chip"
					class:off={!active.includes(f)}
					onclick={() => {
						active = active.includes(f) ? active.filter((x) => x !== f) : [...active, f];
					}}
				>
					{f.replaceAll('_', ' ')}
				</button>
			{/each}
		</div>

		<h2>most diverse streets</h2>
		<ol class="board">
			{#each leaderboard as p, i (p.name)}
				<li>
					<button
						class="row"
						class:sel={selected === p.name}
						onclick={() => (selected = selected === p.name ? null : p.name)}
					>
						<span class="rank">{i + 1}</span>
						<span class="name">{p.name}</span>
						<span class="d">{p.simpson.toFixed(2)}</span>
					</button>
				</li>
			{/each}
		</ol>

		<p class="credits">
			Data: © FSA FHRS open data · © OpenStreetMap contributors · Finsbury Park PoC
			(· drag to orbit · shift-scroll to zoom ·)
		</p>
	</aside>

	<main class="scene">
		<Chart
			geo={{ projection: geoMercator, fitGeojson: streets }}
			z="simpson"
			zDomain={[0, 1]}
			zRange={[0, 120]}
			c="simpson"
			cDomain={[0, 1]}
			{cScale}
			view={perspective({ rotate, tilt })}
			transform={{
				mode: 'canvas',
				drag: 'rotate',
				scrollMode: 'scale',
				scrollActivationKey: 'shift'
			}}
			onTransform={({ rotation }) => {
				if (dragging && rotation) [rotate, tilt] = [rotation.x, rotation.y];
			}}
			ondragstart={() => (dragging = true)}
			ondragend={() => (dragging = false)}
			tooltipContext
			padding={24}
		>
			<WebGL>
				<Light azimuth={315} altitude={40} shadow />
				<Light type="ambient" intensity={0.5} />
				<GeoPath
					geojson={streets}
					z="simpson"
					fill={(f) => cScale(f.properties.simpson)}
					stroke="#10141d"
					strokeWidth={0.5}
					motion={{ type: 'tween', duration: 900 }}
				/>
				{#if selectedFeature}
					<GeoPath
						geojson={selectedFeature}
						z="simpson"
						fill={(f) => cScale(f.properties.simpson)}
						stroke="#ffd166"
						strokeWidth={2.5}
						motion={{ type: 'tween', duration: 900 }}
					/>
				{/if}
			</WebGL>
			<Tooltip.Root>
				{#snippet children({ data })}
					<Tooltip.List>
						<Tooltip.Item label={data.properties.name} value={data.properties.simpson.toFixed(3)} />
						<Tooltip.Item label="venues" value={data.properties.n} />
						<Tooltip.Item label="kinds" value={data.properties.kinds} />
					</Tooltip.List>
				{/snippet}
			</Tooltip.Root>
		</Chart>
	</main>
</div>

<style>
	:global(html, body) {
		height: 100%;
		margin: 0;
		background: #0b0e14;
		color: #e8eaf0;
		font-family: ui-sans-serif, system-ui, sans-serif;
		overflow: hidden;
	}
	.app {
		display: flex;
		height: 100vh;
	}
	.panel {
		width: 320px;
		flex: none;
		padding: 20px;
		box-sizing: border-box;
		background: #0e121b;
		border-right: 1px solid #232936;
		overflow-y: auto;
		z-index: 2;
	}
	h1 {
		font-size: 1.25rem;
		margin: 0 0 6px;
		letter-spacing: 0.02em;
	}
	h2 {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.14em;
		color: #8b93a7;
		margin: 18px 0 8px;
	}
	.tagline {
		font-size: 0.8rem;
		color: #aab2c5;
		margin: 0 0 14px;
		line-height: 1.45;
	}
	.legend {
		display: grid;
		gap: 4px;
		margin-bottom: 6px;
	}
	.ramp {
		height: 10px;
		border-radius: 5px;
	}
	.word {
		font-size: 0.7rem;
		color: #8b93a7;
		font-style: italic;
	}
	.word:first-child {
		text-align: left;
	}
	.word:last-child {
		text-align: right;
	}
	.legend {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 8px;
	}
	.toggles {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.chip {
		font-size: 0.72rem;
		padding: 3px 9px;
		border-radius: 999px;
		border: 1px solid #2c3444;
		background: #131826;
		color: #cdd4e4;
		cursor: pointer;
	}
	.chip.off {
		opacity: 0.35;
		text-decoration: line-through;
	}
	.board {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 4px;
	}
	.row {
		display: flex;
		gap: 8px;
		align-items: baseline;
		width: 100%;
		padding: 6px 8px;
		background: transparent;
		border: 1px solid transparent;
		border-radius: 8px;
		color: inherit;
		font: inherit;
		cursor: pointer;
		text-align: left;
	}
	.row:hover {
		background: #151b29;
	}
	.row.sel {
		border-color: #ffd166;
	}
	.rank {
		width: 18px;
		color: #8b93a7;
		font-size: 0.75rem;
	}
	.name {
		flex: 1;
	}
	.d {
		font-variant-numeric: tabular-nums;
		color: #fde725;
		font-weight: 600;
	}
	.credits {
		margin-top: 20px;
		font-size: 0.68rem;
		color: #5d6577;
		line-height: 1.5;
	}
	.scene {
		flex: 1;
		min-width: 0;
	}
</style>
