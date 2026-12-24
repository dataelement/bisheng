# Brand loading animation

## Acceptance criteria

- Platform and Client use the configured artwork for startup and independent empty content areas. A warm start uses the cached choice until the fresh configuration arrives. A failed image falls back to the system spinner.
- The settings preview renders the draft. Both built-in animations retain their own motion. New custom artwork starts with no additional motion. GIFs keep their native animation. Other custom artwork supports an optional spin, pulse or bounce.
- Selecting the system default or clearing additional motion clears the old choice on the next runtime response, including when a cached configuration exists.
- Controls, inline states, incremental list loading and actions on existing data use normal feedback. Skeletons and dedicated task animations remain independent. Only one loading indicator appears per content region.
