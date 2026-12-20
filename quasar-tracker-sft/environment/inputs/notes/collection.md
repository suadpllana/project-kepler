# tracker-qa collection, collect box

- Kicked off at 12:40:23Z, done at 13:43:46Z. Both jobs on the pool as usual: tracker-qa (25/min, exported, project lanes) and evalbot-regression (600/min, the nightly regression bot's curve pulls, spread over whichever worker is least busy, logged but never exported). 8 workers x 8 slots, debug logging on for this run.
- First run on the new client (own connection pool instead of httpx; see code/agentrun/net). Read timeout 3 s, 8 connections per worker, connections recycled after 45 s.
- Tracker was shedding some load: 3868 of 66952 requests in the egress log got a 429. The client backs off and retries those.
- The tracker's metric store compacts every few minutes and history/metric reads get slow while it does (minutes with calls over 2.5 s: 12:40, 12:41, 12:42, 12:45, 12:46, 12:49, 12:50, 12:51, 12:53, 12:54, 12:57, 12:58 ...). 663 requests hit the client read timeout and were retried; the proxy logged 416 504s. Retries went through and sessions finished, so I left it.
- Tracker maintenance from about 13:05:21Z to 13:07:01Z: everything came back 503 with Retry-After 3. Sessions that ran out of retries ended with tracker_error, and the export filter drops those.
- After the maintenance the platform team re-ingested validation metrics for batch-scaling, long-sft, qat-int8, tokenizer-bpe, vit-pretrain (val_loss/val_acc had been logged one eval interval off). For those projects, values fetched before and after the maintenance differ. Expected: the later ones are the corrected values.
- Known teacher issue (planner-v3): best_of_tag sorts ascending whatever the metric, so for val_acc it names the worst run. Ticket is open; those answers get rewritten later, the examples themselves stay.
- Some runs were still running during the collection, so two examples about the same running run can show different steps and values. Expected.
- Export: 1584 tracker-qa sessions, 1347 kept by the export filters.
