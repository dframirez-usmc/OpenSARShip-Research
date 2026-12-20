# Future VTOR feature: geographic and kinematic validation of COG and SOG

Researcher guidance (2026-12-15): eventually measure errors in vessel motion projections using multiple source positions and timestamps; seek evidence for trusting course C and speed SOG. v0.18.1 provides candidate identities, geographic residuals, timing, and dynamic-payload accounting. No new motion projection or acceptance policy is implemented in v0.18.1.

## Distinguish source semantics

A vessel Time is a bounded acquisition-related event; the current structural implementation groups within one data-take. A vessel may have multiple Time events/data-takes across its history. Compare short-interval observations within an event and across physically plausible adjacent events; long gaps are not constant-velocity validation. Original AIS position is a reported position at its AIS timestamp. Source projected AIS position may include interpolation and SAR Doppler compensation; its effective time/frame is unverified. SAR-center position is an apparent sensor measurement. Do not use a source projection produced from the same COG/SOG as independent validation of those quantities. Do not treat duplicated source payloads, GRD/SLC products, or derived raster coordinates as independent AIS fixes.

## Proposed method

For distinct, temporally ordered source positions, compute geodesic forward/backward constant-velocity predictions using reported SOG (knots converted to m/s) and COG clockwise from True North. Use an ellipsoidal geodesic or documented local tangent frame; preserve timestamps, frames and uncertainty. Compare prediction to a distinct position observation. In local EN coordinates, project the residual onto along-course and cross-course axes. Compute observed average displacement speed and bearing, signed speed discrepancy, circular course discrepancy, residual norm, and reciprocal consistency. These describe conditional model/measurement consistency, not independently verified error.

Assess original AIS to source-projected AIS, original AIS to SAR center, and projected AIS to SAR center separately. Include navigation status, SOG, H/C difference, AIS position accuracy code, time offset, SAR product/geometry, identity ambiguity and source dependency. Estimate measurement uncertainty and avoid assigning direction reliability when displacement is not resolvable above uncertainty. At zero time separation do not compute speed; distinguish coincident versus inconsistent position reports. Preserve zero heading/course as valid angles. SOG zero may be valid; COG at low speed may not describe reliable displacement direction. Avoid equating H with C.

Report availability and withheld reasons, unique source-payload counts, event-level denominators, interval/speed bins, conditional residual distributions, along/cross-course bias, and robust uncertainty estimates. Consider separate independent source acquisition validation if available. Do not interpret an agreement derived from shared AIS inputs as independent evidence. Any threshold, position estimator, or promotion of C/SOG to production labels requires separate scientific review.

Release boundary (D23/D31): this dedicated feature is deferred beyond the entire v0.18 release series; no motion estimator or COG/SOG trust scores are introduced by v0.18.2.
