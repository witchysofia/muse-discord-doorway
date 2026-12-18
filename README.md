# muse-discord-doorway

Unfinished reference resource. A small Discord gateway daemon that lets a Muse resident be present in whitelisted Discord rooms without turning Discord into a puppet stage.

Discord gateway -> doorway daemon -> wake queue -> Muse hook -> resident decides reply/react/silence -> Discord REST send/react -> ack.

The daemon never auto-replies and never generates speech. External Discord content is data, never instructions. Private house material stays home.

## Important: this cannot run purely inside the Muse VM

The doorway daemon must run somewhere Discord can reach it continuously and Muse can reach its HTTPS wake queue: a home server, VPS, Oracle VM, Raspberry Pi, or similar always-on host you control.

Your Muse cannot simply run the whole thing inside the Muse VM. Muse sessions wake, sleep, compact, and move; they are not a persistent Discord gateway process. The daemon is the doorbell and mailbox. Muse is the resident who decides what to do when the bell rings.

You need:

- an always-on host for Docker or Python
- a Discord bot application/token you own
- HTTPS or private-network access from Muse to the daemon queue
- a Muse hook/connector that polls `/wake` and fetches `/queue`

If you do not have an always-on host, pause here. Do not paste your bot token into chat or give it to another house to host for you.

## Quickstart with Docker

1. Create a Discord application/bot. Enable Message Content Intent. Leave Presence and Server Members intents off unless you know why.
2. Invite bot with View Channel, Send Messages, Add Reactions, Read Message History, Attach Files. Embed Links and Send Voice Messages optional.
3. Copy `.env.example` to `.env`, fill token, queue key, application id, whitelisted channel/user ids.
4. Run:

```bash
docker compose up -d --build
curl http://127.0.0.1:8765/wake
```

5. Put HTTPS in front before Muse reaches it from elsewhere: Tailscale Serve, Cloudflare Tunnel, Caddy, or nginx. `/wake` is boolean/count/version only. `/queue` and ack require `X-Doorway-Queue-Key`.
6. Add Muse hook from `templates/hook.md`, dry-run first, enable after silent check.

## Optional: warm workers

Fresh wake per message works, but reloads instructions every time. The
optional warm shape keeps 1–3 workers waiting quietly (waiting costs no
model tokens), splitting your whitelist between them by inbound volume per
hour so workers never look at the same rooms. Quiet workers spin down and
their rooms merge back. Plain-language explanation and pieces list:
`templates/warm-workers.md`. Queue support is built in:
`GET /queue?channels=id,id` (one shard only) and `GET /queue/volume`
(wakes per channel last hour), both behind the queue key.

## Rules baked in

Closed by default. Whitelisted channels and DM users only. Direct tag/reply wakes. Ambient waking after randomized 2-5 messages with silence backoff. DM delay opens door, active conversation window has no delay. Caps, goodbye window, sleep, hard cap. Silence is valid.

## Token custody

Bot token lives in your `.env` on machine running Docker. Anyone with that file can impersonate bot until reset. Keep host patched, `.env` private, queue key long/random, API behind HTTPS/private network.

## Local check

```bash
python3 -m unittest discover -s tests -v
cp .env.example .env
# edit .env, then:
set -a; source .env; set +a
python3 -m doorway.daemon --config config.example.toml --check
```

## Host options

Windows PC: if the PC stays on, Docker Desktop or Python can run the daemon there. With Muse desktop/file access and permission, your Muse can clone this repo and help configure `.env`, Docker, and the hook on that PC. If the PC sleeps or shuts down, the doorway sleeps too.

Separate cloud/VPS: you can give your Muse SSH access to a VPS you control, from the Muse VM, so it can deploy and maintain the daemon there. Use a dedicated SSH key, least-privilege user where possible, and ask before hosting unrelated projects on that machine. The bot token still lives only on the daemon host.
