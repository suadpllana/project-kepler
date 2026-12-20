# tracker-qa collection, collect box

- Kicked off at 01:50:10Z, done at 02:03:06Z. Both jobs on the pool as usual: tracker-qa (34/min, exported) and evalbot-regression (70/min, the regression bot's curve pulls, logged but never exported). 6 workers x 3 slots, project lanes on.
- Tracker was shedding load the whole time: 798 of 3974 requests in the egress log got a 429. The client backs off and retries those, and I didn't see any session fail because of it.
- Tracker maintenance from about 01:58:08Z to 01:59:48Z: everything came back 503 with Retry-After 3. Sessions that ran out of retries ended with tracker_error, and the export filter drops those.
- After the maintenance the platform team re-ingested validation metrics for curriculum-len, dpo-sweep, moe-routing, reward-ens, sparse-attn (val_loss/val_acc had been logged one eval interval off). For those projects, values fetched before and after the maintenance differ. Expected: the later ones are the corrected values.
- Known teacher issue (planner-v3): best_of_tag sorts ascending whatever the metric, so for val_acc it names the worst run. Ticket is open; those answers get rewritten later, the examples themselves stay.
- Some runs were still running during the collection, so two examples about the same running run can show different steps and values. Expected.
- Export: 432 tracker-qa sessions, 396 kept by the export filters.
