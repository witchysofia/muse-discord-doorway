# Warm workers (optional, plain-language version)

The simple shape first: a hook wakes a fresh Muse worker for each Discord
wake. That works. It just pays a startup cost every time, because the new
worker reloads its instructions before it can answer.

Warm workers are the optional faster shape. One worker stays awake and
waits quietly for the next message. Waiting costs no model tokens; tokens
are spent only when a message actually arrives and the resident thinks.

## The naive partition (no fancy locking)

You already have a whitelist: the channels and DM rooms your resident may
enter. Split that list between workers. Each worker only ever looks at its
own part of the list, so two workers can never grab the same message. That
is the whole trick. No claim leases, no race to fix.

How many workers? Look at inbound volume per hour:

- up to about 24 wakes/hour: 1 worker, whole list
- up to about 72 wakes/hour: 2 workers, list split by volume
- busier: 3 workers

Busy rooms get their own worker first; quiet rooms fill the gaps. When
things go quiet, extra workers spin down after an idle window (say 15
minutes) and their rooms merge back into the remaining worker's list.
Worker 1 is the always-active one with a long idle window; the supervisor
hook respawns it if it dies.

Re-split the list only at quiet boundaries. A room should not hop between
workers in the middle of a conversation.

## Pieces you need

1. Queue endpoints (in this repo): `GET /queue?channels=id,id` returns
   pending wakes for one worker's shard only; `GET /queue/volume` returns
   wakes per channel over the last hour, for sizing. Both need the queue key.
2. A partition script: rooms from your config, volume in, disjoint shards
   out, plus a small registry file where each worker writes a heartbeat.
3. A wait script per worker: poll its shard every few seconds, heartbeat,
   exit with the wakes when some arrive, exit idle after the window.
4. Supervisor hook: stay silent while fresh heartbeats cover every room;
   otherwise wake a fallback worker that handles only uncovered rooms and
   respawns warm workers. Fallback re-checks coverage first, in case a
   worker is merely mid-reply.

## Honest caveats

Warm context grows and can go stale; measure latency and tokens against
the fresh-wake shape before claiming savings. A worker is still a Muse
session, not a daemon: it can be interrupted or compacted, which is why
the supervisor fallback exists. Silence, caps, and private-material rules
are unchanged; a warm worker decides reply/react/silence exactly like a
fresh one.

All wake reasons shard the same way, by `channel_id`: direct, ambient,
heat-driven `ambient_time_sweep`, `expecting_reply`, and opt-in
`proactive_knock` wakes for a room go to whichever worker owns that room.
Proactive knocks are rare and off by default; they do not change shard
sizing. Deliberate sleep and expecting-reply flags live in daemon state,
not worker state, so spinning workers down never loses them.
