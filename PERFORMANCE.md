# Performance and delivery

The site separates the complete metadata export at `data/games.json` from the compact homepage payload at `data/browse.json`. The latter retains the fields used for search, sorting, charts and timeline cards, plus the current and upcoming offers. Both are generated from the same database snapshot during a build.

On the Windows development checkout with 665 entries, the homepage payload changed from 711,219 to 212,338 bytes (70% smaller). Local gzip sizes were 62,964 and 43,200 bytes (31% smaller). These are payload measurements rather than browser load timings. A warm site build was about half a second both before and after the changes. No end-user latency improvement was measured.

Image sync checks each source and destination once, copies changed files and retains the missing-image checks. The timeline already renders in batches and search is debounced. SQLite already indexes promotion joins and status filters. The audit did not find evidence that more database indexes, an additional image pipeline or a new frontend dependency would pay off at the current size.

Scheduled workflows retain the lightweight API hash check. A changed feed or manual dispatch runs the scraper. Push-triggered deployments use the committed database and images, so a code or historical data release can proceed during an Epic outage. The service worker fetches its cached site resources from the network first and uses its offline copy when the request fails. Activation removes previous caches belonging to this app.

For a repeatable check, run the test suite and generate the site twice in the same checkout. Time the second build, record the two JSON file sizes, and test online and offline loading in a browser if changing the service worker. A cold build also includes copying images. Hosted workflow times include GitHub queueing, checkout, caching and deployment and should be measured separately.
