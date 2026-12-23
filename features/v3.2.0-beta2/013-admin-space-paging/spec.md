# Admin space paging: spec

The admin sidebar uses one scroll area without a shared paging button. Each group requests up to 200 spaces. Show both headings with three skeleton rows each immediately on initial load. Replace placeholders as data arrives without a minimum wait. Request personal spaces after departments finish or collapse. Use standard group toggles and single-header stickiness. Search both groups independently. Retain pages on collapse, stop when both groups close and allow retry after errors. Ordinary navigation stays unchanged.
