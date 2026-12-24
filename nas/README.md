# NAS side

Two optional services. Nothing here holds a real value: each has an `.example` file to
copy, and the copies are gitignored.

## `fwd/` — the forward proxy

A tinyproxy container that every request from the browser side goes through (see
"Everything goes through the proxy" in the main README). Copy `tinyproxy.conf.example` to
`tinyproxy.conf`, set its `BasicAuth` line, build the Dockerfile, and publish its port on
your LAN or tailnet only. It allows `CONNECT` to ports 443 and 563 and nothing else.

## `automatic/` — the service behind Automatic mode

One small container (Python standard library, no image to build) with two jobs:

- **the gate** on `172.17.0.1:8791`, reachable only from other containers: Sonarr's
  download client, standing in front of the seedbox's qBittorrent, holding every torrent
  until its file list has been read;
- **the API** on `:8790`, token required: what Magnet's Automatic mode shows and does,
  and where Magnet sends its list of sites.

| File | What it is |
|---|---|
| `app/automatic/` | The service: `gate.py`, `rules.py` (what a release may contain), `scout.py` (first copy fast, a better one within the week), `api.py`, `sources.py` (sites to Prowlarr indexers), `qbit.py`, `sonarr.py`, `store.py`, `decider/` (your AI, if you connect one) |
| `formats/` | TRaSH Guides' Sonarr custom formats (MIT), vendored; the scores are in `setup_sonarr.py` |
| `tests/` | `python3 -m unittest` against in-process fakes of qBittorrent, Sonarr and Prowlarr |
| `docker-compose.yml` | Every machine-specific value comes from `.env` |
| `site.env.example` | Copy to `site.env` (gitignored): your seedbox, paths and service addresses |
| `deploy.sh` | Run from the Mac: copies the service, turns `site.env` into `.env` plus generated secrets, starts it; `--token` gives Magnet the API token |
| `setup_sonarr.py` | Points Sonarr at the gate, adds the Magnet profile, monitors new episodes only. `--plan` first. All or nothing, and keeps the pre-setup state as `rollback/sonarr-original.json` |
| `rollback_sonarr.py` | Undoes `setup_sonarr.py` from its snapshot |

### An AI of your own (optional)

The service can ask an AI you connect to order two rows of Plex every night. It is off until you switch it on, and
everything runs without it.

1. In `site.env`: `OWNER_TZ`, `DECIDER_LIBRARIES` and `ROWS_DIR`, then deploy. The file says what each one is.
2. Enter the key, if your AI has one. It is asked for, never shown, and goes to that address only:
   `docker exec -it magnet-automatic python -m automatic.decider.key https://ai.example.com`
   Or send it: `PUT /v1/decider/key` with `address` and `key`, over Tailscale or https only. An empty key takes the saved one away.
3. Connect it: `PUT /v1/decider/connection` with `style` (`openai` or `claude`), `address`, `model`, and
   `tokens_month`, the monthly limit. An address outside your home needs `https://`, the limit, and `"agreed": true`:
   your titles and what you watched go to that company.
4. Test it: `POST /v1/decider/test`, then `GET /v1/decider`. The test uses made-up titles.
5. `DECIDER_ROWS=on`, and deploy.

At night the script that fills the rows leaves `candidates.json` in `ROWS_DIR` and finds `order.json` there by 04:00.
With no order from that night it uses its own. `GET /v1/decider/runs` lists what was asked, and one run shows the
whole page and answer. `POST /v1/decider/rows` orders both rows now, through the same checks; the script takes that
order if it runs again the same day, and the night's own order comes all the same. Your own lines about your taste go into `decider/words.md` in the service's data folder,
each beginning with its date: `- 2027-10-02: more films with ships`. `GET` and `PUT /v1/decider/words` read and change them as plain `text`, a line each: the service
puts the dates before them, and leaves whatever else is in the file. A `PUT` has the text it started from as `was`, and is refused (409) when the
lines there now are others.

The same AI can say once a week which titles in the automated folders would be missed least.

1. Give each volume a goal: `PUT /v1/decider/goals` with `path` and `goal` (a percentage; 90 until you set one).
2. `DECIDER_CHOOSE=paper`, and deploy. Then `PUT /v1/decider/stage` with `{"stage": "paper"}`.

`DECIDER_CHOOSE` says how far it may go, and the stage goes no further. On `paper` there is only the list, and no title
leaves. With `ask` a title leaves when you say yes to it. With `auto` one on the list leaves by itself after a week, or after
a day when something waits for its room, unless you say no; one that stays still needs your yes. That week begins when the
title is listed, or when you switch to `auto` if that is later. What leaves goes to the Trash and is deleted for good 30 days
later, so both need `TRASH=true`; without it they go as far as `paper`. Setting `TRASH` back to false takes back what still
waits to go there. What has begun to move ends up there, and nothing is deleted until you set it to true again.

The Trash gives way to what is new. When a copy from the seedbox, a move between volumes or an import doesn't fit, it waits, and
the oldest titles in that volume's trash folder are deleted before their 30 days, as many as it takes and once nobody is
watching. The same happens when less than 50 GB is free on a volume. Only titles from folders whose names end in `-automated` go
early: what you took out of your own folders always keeps its 30 days.

The move waits while somebody watches, for hours if need be. Until it begins, your no, Keep or taking your yes back still
stops it. So does a play, a tag, or a change of its files, and for one that leaves by itself also a stage lower than `auto`.
Your own Move to Trash stops with `POST /v1/trash` and `{"do": "stop", "folder": ...}`. Once the move has begun, use Put
Back.

The week and the 30 days count only while the service runs with the right time: after a pause of more than an hour every date
moves on by as long. Put Back keeps a title for the same time as a no, 8 weeks, and so does stopping your own Move to Trash.

On Sunday at 04:30 (`OWNER_TZ`) it is asked about the volumes that are over their goal, and `GET /v1/decider/week` has the
list with every title's files. Titles you are watching or keep, and those without a working link, never stand on
it. A volume over 95% is asked about on any night. `POST /v1/decider/choose` asks now, and `POST /v1/decider/room` with
`path` asks for one volume. What is in the Trash counts as gone here, though it fills the disk until it is deleted; a title
there that waits for you doesn't.

With `DECIDER_MESSAGE=on` the AI may write to you, once a week at most: on Sunday after 04:05, and only when what it put in
front and what you watched don't fit together. `GET /v1/decider/message` has the message, and `POST` takes `{"do": "answer", "id": 1, "answer": "Keep
Trying"}`, or `do` as `seen`, `close`, or `now` to have it asked at once. Your answer is read before the next order; the message itself
changes nothing. `PUT` with `{"write": false}` ends it. It needs `DECIDER_ROWS`, and the genres of the catalogue.

Without any AI, `POST /v1/decider/keep` with `folder` and `keep` (true or false) keeps a title: it stays from that moment, and
with `LIBRARY_MOVE` on it moves to your own folder. False moves it back; that deletes nothing, and it stays there for thirty
days at least, unless you say yes to letting it go. Asking for the opposite takes back a move that hasn't begun. A title in the
Trash, or on its way there or back, can't be moved back like that: the answer is 409, and nothing changes.

Run the tests with:

```bash
cd nas/automatic && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=app:tests python3 -m unittest discover -s tests -v
```
