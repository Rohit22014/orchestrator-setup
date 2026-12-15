---
name: photo-frontend-design
description: Design and verify accessible photography journeys. Use for new or changed rendered UI, photography grids, maps, lightbox interactions or visual evidence review.
---

# Frontend design

## Workflow

1. Identify the existing tokens, type scale, spacing rhythm and responsive breakpoints. Read the relevant design decision and compare the closest existing component before adding a new pattern.
2. Let photography lead. Preserve intended aspect ratios, reserve image space and use consistent crop rules. Use synthetic or approved public images only. Keep Grid semantic and server rendered. Defer Globe and watermarked lightbox assets until interaction.
3. Test narrow, wide, zoomed and touch layouts. Verify keyboard order, visible focus, focus restoration, alternative text, contrast, announcements, reduced motion and a non-map route to equivalent content.
4. Check loading, empty, offline or error, permission, processing and removal states where applicable. Never expose private metadata, original paths or hidden geography in markup, URLs or browser state.
5. Builders collect evidence using photo-browser-evidence. QA inspects it independently. Compare before and after at the same viewport and record remaining limitations.

Return affected states, tested viewports, measured accessibility and performance results, and reproducible evidence. Stop when a required manual check is unavailable.
