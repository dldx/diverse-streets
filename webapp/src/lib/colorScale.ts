/**
 * Colour-ramp position in [0,1] for raw Simpson, log-scaled so the most
 * diverse streets occupy more of the ramp. We scale log(1 - Simpson) =
 * log(Σ p_i²) (the concentration / two-random-venues-match probability),
 * which expands the high-diversity end. `lo`/`hi` clip the domain.
 *
 * Note: a plain log(Simpson) would be undefined at 0 and, worse, compresses
 * the diverse end — the opposite of what we want. Scaling log(1 - Simpson)
 * turns the far end of the range (small concentration, high diversity) into
 * the wide end of the ramp.
 */
export const RAW_DOMAIN = [0.2, 0.9] as const;

/** keep 1 - value away from 0 so the logarithm stays finite */
const EPS = 1e-6;

export function logDiversityT(
	value: number,
	lo: number = RAW_DOMAIN[0],
	hi: number = RAW_DOMAIN[1]
): number {
	// degenerate / empty domain: no ramp to apply
	if (!(hi > lo)) return 0;
	const v = value < lo ? lo : value > hi ? hi : value;
	// concentration 1 - Simpson, clamped below 1 so log() is defined
	const concLo = Math.max(EPS, 1 - lo);
	const concHi = Math.max(EPS, 1 - hi);
	const conc = Math.max(EPS, 1 - v);
	const t = (Math.log(concLo) - Math.log(conc)) / (Math.log(concLo) - Math.log(concHi));
	return t < 0 ? 0 : t > 1 ? 1 : t;
}
