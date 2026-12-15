# Frontend performance

- Establish the ticket budget and repeatable baseline for device, viewport, network, CPU, fixture size and cache state. Record actual measurements and variation for LCP, INP and CLS. Distinguish lab proxies from field measurements.
- Compare initial Grid chunks, transferred bytes, image requests and hydration work. Check that MapLibre, Globe assets and watermarked lightbox requests remain absent before the appropriate interaction.
- Verify derivative sizing, responsive sources, reserved dimensions, visible-image priority and lazy loading off screen. Inspect keyboard interactions during slow loads.
- Verify cache keys and invalidation after removal, privacy edits and geographic changes. Never use originals as a fallback. Report the exact regression and affected route if a budget fails.
