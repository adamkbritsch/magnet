<p align="center">
  <img src="assets/app-icon.png" alt="Magnet" width="128">
</p>

<h1 align="center">Magnet</h1>

<p align="center"><b>A browser for torrent sites. A built-in file downloader. New TV episodes, fetched automatically.</b></p>

Magnet is a Mac app for people who download with torrents. It does three things, in one
window:

1. **A browser for torrent sites** — with the ads, fake download buttons and pop-ups
   blocked, and magnet links sent straight to your torrent client.
2. **A built-in file downloader** — brings finished downloads home from your seedbox, and
   handles files a site offers you directly.
3. **Automatic TV** — follow a show, and each new episode is downloaded when it airs.

In the app these are **Browser** (⌘1) and **Transfer** (⌘2); automatic TV lives inside Transfer.

A *seedbox* is a rented server that runs your torrent client — Magnet works with
qBittorrent. A *NAS* is the storage box at home where your library lives. The browser
needs neither; the file downloader and automatic TV use both.

## What it does

### 1. A browser for torrent sites (Browser)

- **Ads and fake downloads are blocked.** uBlock Origin's filter lists are built in, and
  ads a site serves itself are caught too.
- **Magnet links go straight to qBittorrent**, and qBittorrent's own window sits in a pane
  beside the browser, so you can watch the torrent arrive.
- **Dead sites keep working.** When a site's address stops answering, Magnet switches to
  one of its mirrors.
- **A browser, not just a page.** Tabs, back and forward, an address bar that also
  searches, and a bookmarks bar of your sites with their icons. Your tabs come back when
  Magnet opens again.
- **Pages cannot run off with you.** A page cannot send you to another site or start a
  torrent unless you clicked it. A window a page opens by itself is dropped; a link meant
  to open in a new window gets a tab only when you clicked that very link.
- **Sites load even where they are blocked.** Every page goes through a proxy you run (see
  [What you need](#what-you-need)).

### 2. A built-in file downloader (Files)

- **Files** shows two of your seedbox, your NAS and this Mac side by side, with a transfer
  queue beneath. Send a finished download from the seedbox to the NAS or to this Mac, or
  send files from this Mac up. Copies between the seedbox and the NAS run on the NAS
  itself, so this Mac can sleep.
- **Direct downloads** — files a site hands you itself, rather than through a torrent —
  ask you first. They download to this Mac, then move to a shared folder on your NAS,
  sorted into TV, Games, Books and so on by the kind of site they came from.

### 3. Automatic TV (in Files)

- **Follow a show** and each new episode is found and downloaded to your seedbox when it
  airs.
- **It searches the same sites you browse** — the ones in the browser's site bar.
- **It never takes a fake, and keeps the best.** A release with a program in it instead of
  a video is refused. Dolby Vision, 4K and HDR are preferred, in that order; a lesser copy
  can be the first one when nothing better exists yet.
- **It keeps looking for a better copy** for a week after the first one is grabbed, most
  closely in the first two days, when 4K and Dolby Vision releases usually appear.
- **Each episode goes into your library by itself** as soon as it finishes downloading,
  and a better copy found later replaces it.
- **Every file says what it is.** Files tags each show, movie and episode with its
  category, on the seedbox, the NAS and this Mac. Right-click a show's tag to follow it,
  and a wrong tag to change it.
- **You can see and steer all of it:** a history of everything it did, a page per show
  with what the library holds and in what quality, a pause switch, a search on demand,
  per-show quality ("wait for 4K", "wait for Dolby Vision"), and a Mac notification when
  an episode is ready.

## What you need

| To use | You need |
|---|---|
| **Anything** | A Mac with Apple silicon, macOS 14 or later, Xcode's command line tools, Python 3 — and a **forward proxy**: a small server that relays your browsing, so sites load even on networks that block them. It must be an HTTPS-tunnelling (`CONNECT`) proxy; `nas/fwd` has one ready to run on a NAS. |
| **Sending magnets** | qBittorrent with its Web UI turned on, usually on your seedbox |
| **Files** | The Shuttle relay running on your NAS |
| **Filing direct downloads on your NAS** | A shared (SMB) folder on it; without one, direct downloads stay on this Mac |
| **Automatic TV** | Sonarr in Docker on your NAS, plus the service in `nas/automatic` — and Prowlarr, if your site bar should decide where Sonarr searches |

Keep all of these on your home network or a tailnet (a private Tailscale network), never
open to the internet.

## Getting started

Before you build, set two things in `local.env`:

- **A bundle id of your own.** Your settings are stored under it, so pick one and keep it.
- **`MAGNET_HTTP_HOSTS`**: the host of every service you reach over plain `http` (usually
  qBittorrent, the Shuttle relay and the automatic TV service) — the host alone, without
  `http://` or a port, exactly as it appears in the address you will type in Settings.
  macOS refuses plain-`http` connections to anything not listed, and changing the list
  needs a rebuild.

```bash
cp local.env.example local.env      # then edit it
./macapp/build.sh --install
```

The first build downloads the ad-block lists, so it needs network and takes a few
minutes. `--install` puts the app in `~/Applications`.

Open it and, in **Settings**, give it your proxy (**Connection**) and a home site
(**Sites**). That is enough for the browser. Each of the other parts has its own
*Set it up* below.

When macOS asks about the Keychain, choose **Always Allow**. Your proxy and qBittorrent
sign-ins share one Keychain item, so it asks once — and once more after each rebuild,
because a build without an Apple Team ID is new to the Keychain every time.

## The browser (Browser)

**Tabs.** The tabs sit in the window's top row, beside **Browser | Transfer**. **+** or
⌘T opens one on your home site; ⌘-click or middle-click a link to open it in a tab
behind the one you are reading (several open in the order you clicked them; a
`.torrent` or other download still goes straight through). A tab opened from a page
gets no more trust than the click did: an advert redirect is blocked there too. ⌘W closes a tab (closing the last one leaves a fresh
home tab), ⇧⌘T brings back the last one you closed, and ⇧⌘] / ⇧⌘[ (or ⌃Tab / ⌃⇧Tab)
move between them. Tabs come back when Magnet opens again; each loads when you first
look at it. A change of route (Check Again, a new proxy address) keeps every tab's page.

**The address bar.** Shows the site in full and the rest of the address dimmer. Click it
or press ⌘L to type: an address goes there (`https://` is assumed), a pasted magnet link
goes to qBittorrent, and anything else searches your home site. Esc leaves it as it was.

**The star.** Filled when the page's site is one of your sites, under any of its
addresses. Click an empty star to add the site: it joins the bar, Automatic searches it,
and its downloads are caught. A filled star on a site you added asks before removing it;
sites from your Firefox folder are changed in Firefox.

**The site bar.** Your home site first, then your sites, grouped into **Everything**,
**Movies & TV**, **Games**, **Books** and **Other**, filled from a Firefox bookmark folder,
from sites you add, or both. Each shows the site's icon once you have visited it. Click a
site to open it in this tab, or ⌘-click to open it in a new one. Drag a chip to move it
to another section, or right-click it for **Move to Section** and to pick one of its
addresses by hand. This bar is also where automatic TV searches.

**Magnets and torrent files.** Click a magnet and it goes to qBittorrent — only after a
real click on that link, so a page cannot add torrents on its own. A `.torrent` file is
fetched by Magnet itself, with your sign-in to the site, and uploaded to qBittorrent; it
is never saved on this Mac, and a file that only pretends to be a torrent is thrown away.
Adding a site to the bar also installs its search plugin into qBittorrent, so you can
search that site from the client too.

**Which category?** A torrent added with no category, from anywhere (a magnet or
`.torrent` here, qBittorrent's own Add dialog, the MCP server), brings up a question over
the qBittorrent pane and nothing else, opening the pane if it is hidden. Nothing waits for
the answer: a torrent downloads meanwhile, into the main folder. Torrents added while it
is open join the list. Each torrent has its own **Category** menu; the same menu beside
**Select all** gives every ticked torrent one category at once. qBittorrent then moves it
into the category's folder. Every torrent is ticked until you untick one; after that,
newcomers arrive unticked. **No Category** leaves the ticked ones
where they are without asking again; **Cancel** deletes them from qBittorrent, with
anything they had downloaded. Torrents that come with a category (Automatic's, or a
category picked in qBittorrent's dialog) are never asked about, and neither is anything
that was already on the seedbox before this question first ran. One added while Magnet was
closed is asked about when it opens.

Once a torrent has a category, the NAS looks in that category's folders for an older copy
of the same thing: the same title (and year, when both have one), or for TV the same
episode or season of the show. If it finds one, the row stays and asks whether this
replaces it, naming what it found with its size and folder. **Replace** it, **Pick
Another…** (a picker that browses or searches the NAS, starting in that folder), or **Keep
Both**. Until you answer, the NAS holds the torrent's own copy (for an hour at most, after
which it copies as usual). With no lookalike, the row closes as before. A replace copies
the torrent into the old item's folder, the whole torrent for a folder and its biggest file
for a file, instead of to its category's folder. The relay deletes the old item only once
that copy has landed and been checked; if the copy fails or comes up short, both are kept,
and the history says so. **Keep Both** pools the two as versions of one title, once the
torrent finishes: a film that sits loose in Movies moves (with its subtitles and .nfo) into
a new "Title (Year)" folder and the torrent's copy joins it; a film that already has its
own folder just gets the copy added; an episode or season goes into the same season folder.
Nothing is overwritten or deleted, and the question names the folder before you choose.
The category still decides when the torrent leaves the seedbox and whether it waits in
Seeding. The question, and any replace already decided, live on
the NAS, so they show however the category was set and survive Magnet restarting.
Right-clicking a row gives **Category** and **Delete Torrent**; while a row asks, it gives
**Replace**, **Pick Another…**, **Keep Both** and **Delete Torrent**.

**Torrent history.** The bell at the far right of the bar, in the window's top-right corner
and in the same place in Files, lists what became of each torrent, newest first: on the NAS
(and where), in the library, or downloaded to the seedbox when nothing copies it on; and
each one that failed, with the reason -- refused for carrying a program, a copy that did not
finish, Sonarr not importing it, qBittorrent stopping it with an error, or a magnet that
never reached qBittorrent. Its count is what is new since it was last opened, red when
something failed. It reads the NAS's activity every two minutes and qBittorrent as the
category question does, and keeps the last 150 between launches.

**Saved sign-ins.** Sign in to a site once and Magnet keeps the user name and password, in
its own Keychain item, for that exact site (`https://` and `http://` count as different
sites). Next time the site shows a sign-in form, both are filled in. The script that does
this runs apart from the page, which can neither see it nor ask it for anything.

**Translation.** Turn on Settings → Appearance → **Translate pages** and pages in another
language are translated into your Mac's language as they load, including text that
appears afterwards. It is Apple's on-device translation: nothing is sent anywhere, and
macOS asks once to download each language. Turning it off puts a translated page back.

**The qBittorrent pane.** qBittorrent's own interface: beside the browser in a wide window
(1480pt or more), above it in a narrower one. Show or hide it with the sidebar button at
the left of the bar (⌃⌘S). Drag the line between them to resize; double-click it to split
evenly.

**Downloads from a page** ask first — see [Direct downloads](#direct-downloads).

**When the proxy does not answer**, the screen says why where it can tell: if the proxy's
address is a Tailscale one, Magnet asks Tailscale on this Mac whether the NAS's sign-in
has expired (Tailscale keys do, unless key expiry is turned off for that machine), whether
the NAS is offline on the tailnet, or whether Tailscale is off on this Mac. A month before
the NAS's sign-in expires, a line over the browser says so. Give the proxy's home-network
address too (Settings → Connection → **At home**) and Magnet uses it when the usual one
does not answer — still through the proxy, never directly — and says it is doing so.

**Getting out.** The open-in-browser button (an arrow leaving a box, next to the route
indicator) hands the page to your normal browser, outside the proxy, for anything Magnet
will not do — a sign-in, a payment page, a download it refuses.

### How the browser protects you

- **One route.** Every page loads through your proxy. If the proxy is down, nothing loads,
  and Magnet says which address failed — it never quietly browses around it. It must be a
  `CONNECT` proxy because a reverse proxy breaks Cloudflare's "verify you are human"
  check, and a `CONNECT` tunnel does not.
- **Blocking.** uBlock Origin's and EasyList's filter lists, converted to the Mac's own
  content blocker — well over 100,000 rules, refreshed when you rebuild and they are over a
  week old. Ads a site serves itself are caught by shape: anything the size of a standard
  ad, or a wide banner image, that links somewhere else. Cloudflare's check is left alone.
  If blocking is *all* you want, a browser running uBlock Origin does more; Magnet is for
  the rest.
- **Leaving your sites.** Following a link off your sites asks once per site, and only
  after a real click; a page redirecting you on its own is simply blocked.
- **Mirrors.** When a site stops answering, Magnet tries its other addresses and switches
  to one that works, then tries the original again at the next launch. Addresses come from
  mirror sets you define in Settings → Mirrors — which can follow a site's Wikipedia
  article — and from FMHY's published list, which is on unless you turn it off there.
- **Cloudflare's check.** While it runs, the page is covered with a "clearing the check"
  note rather than an empty-looking listing, for at most 15 seconds.
- **Your picks are logged on this Mac.** Each torrent you send is logged locally
  (`~/.claude/prompt-log/torrent-choices.jsonl`) so Automatic can suggest shows you
  already like. When you open the Suggestions tab, the names of your 60 most recent
  picks go to your NAS, and a show title Sonarr does not already know is looked up
  through Sonarr's online metadata service. Nothing else from the log leaves the Mac.
- **A record of what it decided.** Each page load the browser allows, blocks or asks
  about — and which rule decided — is written to
  `~/Library/Logs/Magnet/navigation.log`, with responses, failures and dropped pop-ups,
  so a site that stops partway can be traced. Addresses are kept to scheme, host and
  path (a site that puts its search in the path keeps it there); query strings and
  anything typed into a form are never written. The file stays on this Mac and is
  capped at 2 MB.

## The file downloader (Files)

### Files: seedbox, NAS and this Mac

Two file panes over a transfer queue. Each pane shows your seedbox, your NAS or this Mac —
never the same one as the other. Pick files on one side and **Send** (⌘↩) them to the
folder open on the other, or drag them across: rows dragged from one pane onto the other
are sent into the folder it shows, in either direction (seedbox to NAS, NAS to seedbox, and
to or from this Mac), through the same queue and the same "already there" question as Send.

- **Seedbox → NAS** copies run entirely on the NAS, so this Mac can sleep or travel.
- **To or from this Mac**, transfers pass through the app.
- **Direct Download to This Mac** (right-click anything on the NAS side, in the list or the
  folder tree) copies it straight here: into the folder the other pane shows when that is
  this Mac, otherwise into Downloads. A name already taken gets a number beside it, the way
  a browser download does. Like every transfer to this Mac it goes through the relay over
  Tailscale, which runs over whichever network macOS puts first. For Ethernet to win
  whenever a cable is in, with Wi-Fi as the fallback, put every wired service above Wi-Fi
  in System Settings → Network → ⋯ → Set Service Order.
- You can also move, replace, delete, make folders (on the NAS and this Mac), bulk-rename
  (on the NAS and this Mac), search either side, keep favorites, check a finished copy's
  file count, and read a transfer's log.
- **Move goes between NAS volumes too.** The Move sheet climbs to the NAS's list of
  volumes, so you can pick a folder on another one. Within a volume a move is instant (the
  relay renames it). The relay cannot reach across volumes, so a move to another one is done
  by the automatic service on the NAS, which has every volume mounted: it copies the item
  beside where it goes under a hidden name, checks every file's size against the original,
  renames it into place, and only then deletes the original. It shows in Transfers with its
  progress (stop, retry and clear work as usual; there is no rclone log or verify for it).
  One moves at a time, at the NAS's lowest disk priority, and while Plex is streaming it is
  held to 20 MB/s (`MOVE_STREAMING_MBPS` in `site.env`; 0 waits for the stream to end). A
  name already taken there asks first; only a file can replace a file.
- **Favorites belong to a filesystem.** Each pane's favorites follow whichever of the
  seedbox, the NAS or this Mac it shows, and every change starts from the saved list, so a
  star added in one pane is never lost to the other.
- **Files follows qBittorrent.** While Files is open, Magnet reads qBittorrent's own change
  feed every two seconds, and the seedbox side keeps up without a Refresh:

  | In qBittorrent | In Files |
  |---|---|
  | A torrent is added | Its folder or file appears in the listing (and the folder tree) |
  | Its metadata arrives (a magnet becomes files) | Its files appear |
  | It downloads | A listing of it or its folder updates every 5%, at most every ten seconds |
  | It finishes and starts seeding | The listing refreshes: unfinished `.!qB` names become the real ones |
  | It is renamed, moved (Set Location) or moved by its category | Files follows it; a pane inside it goes to its new place |
  | It is removed | It leaves the listing; a pane inside it steps out to its parent |
  | It errors or loses its files | Files says so |

  And the other way:

  | In Files | In qBittorrent |
  |---|---|
  | Deleting a torrent's folder or file (the sheet says so) | The torrent is removed too, so it does not sit there missing its files |
  | Queuing something from a torrent that has not finished | The torrent goes to the top of the queue and starts; the copy waits for it on the NAS |
  | A copy of a torrent finishing on the NAS | The torrent is tagged **On NAS** |
  | Right-click → **Show in qBittorrent** | The qBittorrent pane opens, filtered to that torrent |
- **Every row says what it is** (see [Categories in Files](#categories-in-files)).
- **Renaming a seedbox item makes a renamed copy.** It copies the item to the folder open in
  the other pane under the new name; the original keeps its name, so it keeps seeding.
- **Deletes on the seedbox or NAS are permanent** (the confirmation says so). On this Mac
  they go to the Trash.
- **Hidden, Files keeps its place** — open folders, history and running transfers — and
  stops checking the relay until you come back.
- **Transfers to or from this Mac run inside the app**, so quitting asks first while one is
  running. NAS transfers carry on regardless.
- **Stopping an upload** to the NAS cuts it off at once; one to the seedbox lets the current
  file finish, so no half-written file is left looking complete.

### Categories in Files

With the NAS service set up (Settings → Automatic), Files has a **Category** column beside
each name and size: TV, Movies, or a category of your own (Settings → Categories). A
category is a place, and a row's tag is decided by where it is and nothing else: what is
directly in a category's folder is tagged, anything deeper (a show's seasons and episodes)
is dimmed, and anything outside every category folder is not tagged at all. The category's
folder itself carries the tag one level up, where its parent lists it (Movies and TV-Shows
on a NAS volume; Movies, TV, Seeding and Hidden in the seedbox's downloads folder), with no
other category offered for it.

| Side | A category's folder | Changing a tag |
|---|---|---|
| **Seedbox** | Its own folder in qBittorrent's downloads folder (Automatic's episodes share `TV` with yours). qBittorrent keeps each category's torrents there, so the folder and the torrent's category are one and the same. How its copy to the NAS is going shows beside the tag. | Gives the torrent that category, and qBittorrent moves it into the category's folder. The menu says what follows, e.g. "copies to the NAS now, then removes it from the seedbox". Not while its copy to the NAS is running. |
| **NAS** | The category's folders in Settings → Categories. Other folders (music, YouTube and so on) are not tagged. | Moves it into that category's folder on the same volume, after you confirm. Nothing is copied, except a TV episode whose show lives on another volume (below). |
| **This Mac** | None, so nothing here is tagged. | Right-click → Category sends it to that category's NAS folder with the most free space (TV: to the show's season folder). |

**Movies and TV take only the video files.** Whichever side it comes from, the folder it
came in, readmes, `.nfo` files, pictures, samples and extras stay behind; subtitles named
after a video go with it.

- **Movies** takes the movie file, into the Movies folder. A film in two parts keeps both.
- **TV** takes the episode files, each into its show's season folder: the folder the
  library already has for the show (on whichever volume), or a new one named from Sonarr.
  An episode goes by the episode number in its own name. When no file has one, the
  download's name decides: one episode's name takes only the biggest video, a season's
  takes them all.

Giving a NAS folder Movies or TV asks first and says which files go where; on the NAS
they move within their volume, or, when the show lives on another volume, are copied
across by the automatic service (the originals stay). A folder with no movie or episode
in it is refused.

A followed show's tag has a bell. Right-click a show's tag (or the row) to **Follow** it,
**Unfollow** it or open its **Show Page** beside the files. Following from a NAS folder
gives Sonarr that very folder, so new episodes land beside the old ones; the show is
recognised by the folder's name and year, and when the name could be more than one show,
Magnet asks which. Movies have no Follow.

**Set it up.** Files talks to the **Shuttle relay**, a small service you run on your NAS
that does the copying. Install it from the Shuttle repository (in the same GitHub account
as this one) by following its setup steps, then enter its address and token in
Settings → Files. If you used the standalone Shuttle app, set `MAGNET_SHUTTLE_BUNDLE_ID`
in `local.env` and its settings are copied in once; the relay's token and address are
kept in `~/Library/Application Support/Shuttle/`.

### Direct downloads

Torrent sites start downloads from clicks on anything — fake buttons, the first click
anywhere on the page. So **every direct download asks first**, in a dialog naming the
file, the site it comes from and its size, with **Cancel** as the default. Tick **Always
allow downloads from** that site and it is not asked about again.

- A file from a site unrelated to the page is refused without asking. A file host you
  really use goes in Settings → Downloads, exactly as the refusal names it.
- An approved file downloads to `~/Magnet-Library` and, once complete, moves to the shared
  folder on your NAS, into a folder for the kind of site it came from.
- Give direct downloads a folder of their own on the share; a folder a media server
  imports from will rename files out from under you.

**Set it up.** In Settings → Downloads, give it your NAS's shared (SMB) folder. Its
password comes from your login Keychain — connect to the share once in Finder and let it
remember. Without a share, or while it is unreachable, files stay on this Mac.

## Automatic TV (Automatic)

Automatic TV is built on two free tools you run on your NAS: **Sonarr**, which keeps track
of TV shows and orders each new episode, and **Prowlarr**, which tells Sonarr how to search
each torrent site. Magnet adds a small service beside them (`nas/automatic`) and Automatic's views at the
top of Files.

Follow a show in **Following**, or right-click its folder's tag in Files. From then on:

1. **When an episode airs,** Magnet asks Sonarr to search the sites in your site bar, and
   keeps asking for two days or until a copy turns up.
2. **The release is checked before it downloads.** Anything with a program in it, no
   episode-size video, or a sample beside an archive is refused, and the next best is tried.
3. **It downloads to your seedbox** and appears on Files' seedbox side, tagged TV, with how
   its copy to the NAS is going.
4. **It goes into your library when it finishes.** Sonarr copies it into the show's
   folder on the NAS, and once it is there the torrent and its files are removed from
   the seedbox.
5. **For a week after the first copy is grabbed, it looks for better** — Dolby Vision
   first, then 4K, then HDR. A better copy replaces the file in the show's folder (the
   old one is deleted unless Sonarr's recycle bin is set) and the worse one on the
   seedbox.

The strip at the top of Files switches between the files and Automatic's views:

| View | Shows |
|---|---|
| **Following** | Your shows. Click one for its page; search to follow another; right-click one to stop following (nothing is deleted). |
| **Coming Up** | The last three days and next four weeks, and where each episode is. An aired episode still waiting has **Search Now**. |
| **Library** | Every film and show on the NAS as a poster, under **All**, **Staying**, **Visiting** and **Offloaded**. Click one for its page; right-click it, or drag it onto a word at the top, to move it between Staying and Visiting. |
| **Arrivals & Departures** | What came into Plex this week, what may leave, and what you moved to Visiting. By default nothing leaves without your yes. With **Ask me before offloading** off, a visiting title may leave by itself; one that stays always needs your yes. |
| **Storage** | What fills each volume, and your goal for it. Over the goal, **Make Room…** offers what could leave, with its size. Under the volumes: the seedbox and the Trash. |
| **Activity** | Everything Automatic did, episode by episode: releases found and refused, downloads, upgrades, copies to the library, season folders. Filter to what is in the library, refused (releases blocked for an executable or no real video, or dropped for stalling), or needs a look. |
| **Suggestions** | Shows still airing that you picked in the browser or watch in Plex. |

**A show's page** lists its seasons and episodes: which are in the library and in what
quality (4K, Dolby Vision, Atmos), what is downloading, what has aired and is still
waiting, and what Automatic has done for the show. An aired episode has **Search Now**
(or, with a copy already there, **Find a Better Copy**, which takes a release only if it
beats it). **New episodes** sets how choosy the show is:

| Choice | What downloads |
|---|---|
| **First good copy** | The first good release as soon as one exists, then a better one for a week. |
| **4K only** | Nothing below 4K, however long that takes. |
| **Dolby Vision only** | Nothing without Dolby Vision, however long that takes. |

Each is a Sonarr quality profile (`Magnet`, `Magnet 4K`, `Magnet Dolby Vision`, the last
two made the first time they are chosen), so Sonarr's own searches hold to it too. A show
on some other profile says so, and choosing one moves it onto Magnet's scoring.

**Match Season.** Each episode's row says what its file is: where it came from (WEB, HDTV,
Blu-ray), its resolution, its codec, and HDR or Dolby Vision. A season whose files are not
all alike says which are which ("E01–E09 are WEB 1080p H.264, about 1.1 GB each; E10 is
HDTV 1080p H.265, 390 MB") and offers **Match Season**: each episode not in the format of
the season's biggest files gets a release in that format, checked like any download, and
once it finishes it replaces the file in the library. Its menu matches to another of the
season's formats instead. This is what Sonarr will not do by itself when it rates the odd
file as good, and it goes by the format rather than by score. Only episodes the library
has are matched: one you deleted stays deleted. A release the check refuses (a fake with
an `.exe` in it, say) is followed by the next best, up to three; with none in the format
yet, it says so and nothing changes.

**Pause** (at the right of the strip) stops Automatic searching for, starting or
copying anything new; downloads already under way finish. A release Sonarr sends while
paused is still checked, and starts when you resume.

**Notifications.** While Magnet is open, whatever is showing, it looks at the NAS
every two minutes and tells you when a new episode is ready in the library, when a better
copy replaced one, and when something needs you (a copy that gave up, a refused seedbox
sign-in). Click one to open Files with the show's page beside it. Turn each off in Settings → Automatic.

Only new episodes are fetched; following a show never downloads its back catalogue.

### What is on the NAS

Magnet can show the whole library, not only what it fetched. A title is either **Staying** or
**Visiting**. Staying is a library folder of your own (`Movies`, `TV`); nothing automatic
takes a title out of it. Visiting is its `-automated` twin on the same volume, where a title
may leave again when room is needed. **Move to Visiting** and **Move to Staying** move the
whole folder, and Plex, Sonarr and the `.nfo` files follow.

A title that leaves goes to **the Trash**, a folder on its own volume that Plex doesn't
read. There it waits for 30 days and is then deleted for good. One that was visiting may go
sooner, if its volume runs out of room for something new. Until then **Put Back** returns it
to where it was; **Delete Now** deletes it at once, after it has named every file.

**Settings → AI** is optional. An AI you name (one that runs at home, or a service with a key)
can order two rows in Plex at night, choose what may leave, and write you a short message on a
Sunday when those rows and what you watched don't fit together. It works only from what the
NAS tells it. Each of the three is off until `site.env` allows it (`DECIDER_ROWS`,
`DECIDER_CHOOSE`, `DECIDER_MESSAGE`); choosing and writing then have a switch in Settings too.
The key is kept on the NAS and is sent there only over Tailscale or `https`.

**Set it up.** In `nas/automatic/site.env`, with `NFO_WRITE=true` and the volumes mounted:
`TITLES=true` shows the pages, `LIBRARY_MOVE=true` lets titles move between Staying and
Visiting, and `TRASH=true` (which needs `LIBRARY_MOVE`) lets them leave. Without one of them,
Magnet hides what needs it.

### Categories

Settings → **Categories** lists the seedbox's qBittorrent categories, kept in step both
ways (a category made or deleted in qBittorrent is made or deleted here, and the other way
round), and the NAS folders each one's finished torrents go to. A category is also a place
on the seedbox: giving a torrent one moves it into that category's folder there, and it is
copied from there. A torrent is copied once it
has finished downloading; the copy is a Files job (it shows in Files → Transfers), file
names are kept as they come, and each category says whether the torrent then leaves the
seedbox (by default it does). No folder is filled past 50 GB of free space on its volume;
a torrent with nowhere to go waits and says why in Activity.

| Category | Gets its category | Where it goes |
|---|---|---|
| **TV** | By itself, when the name has an episode or season marker | Into its show's season folder, on whichever volume already has the show (found by name, or by Sonarr when it knows the show by another one); a new show gets a folder on the TV folder with the most free space. Season packs are split by episode, samples left out. |
| **Movies** | By itself, when the name has a year and a quality or source tag | The movie (and its subtitles, without samples or extras) into whichever Movies folder has the most free space. |
| **Your own** | By you: right-click its tag in Files, or in the qBittorrent pane (right-click → Category) | Copied as it is (programs refused) into whichever of its folders has the most free space. |

Once a volume has a `movies-automated` folder beside its Movies folder, or a `tv-automated` one beside TV-Shows, Magnet
calls the four built-in categories by what happens to their titles: **Movies - Staying**, **Movies - Visiting**,
**TV - Staying** and **TV - Visiting**. Only what you read changes: folders, qBittorrent and Sonarr keep the names they have.

**Every category gets the gate's program check.** As soon as qBittorrent knows what is in
a torrent, one carrying a program (`.exe`, `.scr`, `.msi`, a disk image, an `.app` and the
like) is stopped and **held** on the seedbox, never copied. The next time Magnet opens (or
comes forward, when something new is held) a window lists what is held, with the programs
found, and two choices for each: **Approve** (it downloads and is copied, the check skipped
for it alone) or **Find a Replacement** (it is removed, and the NAS searches for another
release of the same thing, by title, episode or year, and resolution; each candidate is
checked as soon as its file list is known, one with a program in it is skipped, and the
first clean one downloads under the same category). **Later** keeps them for next time.
TV and movies are also checked for a real video before they are copied.

**Plex has to match it first.** Before a Movies or TV download goes into the library, the NAS
asks Plex's own search (with the NAS's Plex account) whether the name will match. A movie is
checked by its video's file name, the name Plex reads from a loose file, and then by the
torrent's name; matched only by the torrent's name, it is copied under that name, as
"Title (Year).mkv" (subtitles follow). A show matches when the library has it already or
Plex knows the title. Only an exact title (and year, give or take one) counts. One Plex
cannot place waits on the seedbox, and Magnet shows a window, checked as soon as its file
list is known, so usually while it is still downloading: **Rename and Try Again** (type the
title as Plex lists it, with its year; Plex is asked again on the spot, and the copy goes
under that name) or **Change Category**. If Plex's search does not answer, it is copied as
before.

Each category can turn the program check off
(Settings → Categories → **Refuse downloads with a program in them**), for when you mean to
download something with a program in it: that category then copies the whole download as it
is, folder and all, with nothing refused, picked out or left behind (TV and Movies too).

**Superseeding.** Every torrent superseeds once it has downloaded -- each category's and
Automatic's own -- for its category's time (Settings → Categories → **Superseeds after
download for**: hours, days or weeks, a week by default, up to a year; Automatic's, a
week). qBittorrent's super-seeding mode is turned on when a torrent finishes and off when
the time is up, and removal after copying waits until then. Once its copy is on the NAS
(Automatic's: once it is in the library), a superseeding torrent moves to a category of its
own, **Seeding**, for the rest of its time: qBittorrent moves its files to
`/seedbox/downloads/Seeding`, where Files shows them, and the qBittorrent pane lists it under
Seeding and not under All. When superseeding ends it is removed, or goes back to its own
category if it stays (Automatic's go back to TV, where Automatic removes them). Seeding is
never offered as a category to pick, and one moved out of it by hand stays where it was
put. To undo it, `docker exec magnet-automatic python -m automatic.unpark` moves every
torrent the NAS put in Seeding back to its own category. Superseeding is passive: when the
seedbox runs short of room for what is still downloading (plus the reserve the gate keeps),
superseeding torrents that would leave anyway -- copied to the NAS, in a category that
removes them -- stop early and are removed, the longest-seeded first. A torrent kept on
purpose, or not yet copied, is never removed for room.

**Hidden.** To get a torrent out of sight -- a download that will take a long time, say --
give it the category **Hidden** in the qBittorrent pane (right-click, Category, Hidden). The
pane then lists it under Hidden and not under All, and qBittorrent moves its files to
`/seedbox/downloads/Hidden`. To the NAS it is still its own category's, the one it had
before, so it is copied there when it finishes, as if it had never moved; it stays in Hidden
until it is removed. Give it any other category to bring it back. A torrent that had no
category before is only out of sight: nothing is copied until it gets one. Automatic's own
can't be hidden, since Sonarr follows its downloads by their category: the NAS puts them
back in TV. Hidden is never offered for a new torrent or as a NAS category.

**The seedbox's real room.** A shared seedbox reports its whole server's disk as free
(terabytes), not your plan. Set the plan's size in Settings → Automatic → **Seedbox plan**
and the room is worked out instead: the plan less what the seedbox holds -- every
torrent's downloaded bytes from qBittorrent, plus everything else there, counted through
the Files relay every half hour. That figure decides when new downloads may start, when
superseeding gives way, and is what Automatic's status line shows ("690 GB free of 750
GB"). qBittorrent's own pane still shows its server-wide figure.

Only torrents added after categories first ran are given a category by
themselves, so nothing already on the seedbox is swept up, and Automatic's own downloads (in TV,
but known to the gate) are left to Automatic. Plex is told about each folder something lands in.

### How automatic TV works

- **The gate** is the part of Magnet's service that sits between Sonarr and your real
  qBittorrent. Sonarr sends downloads to it as if it were qBittorrent. It reads each
  release's file list before anything downloads and refuses the bad ones — `.exe` and every
  other way to package a program (`.scr`, `.msi`, `.dmg`, `.iso`, shortcuts, scripts),
  including names disguised with invisible characters. A refused release is blocklisted in
  Sonarr, which tries the next. The gate keeps your qBittorrent sign-in to itself, and
  holds new releases while the seedbox has less than 100 GB free.
- **The scout** is the part that decides when Sonarr searches: every 20 minutes for the
  first six hours after an episode airs, then every two hours until two days after it
  aired. Once a copy is grabbed, it looks for a better one for a week: every 20 minutes
  for the first six hours, hourly until two days have passed, then every six hours. It
  reads the results itself and takes a release only if it beats the best copy there
  already is — downloading, finished, on its way to the NAS or in the library — by the
  profile's minimum upgrade, so a second copy of what you have is never fetched. A
  download that stops moving for three hours, or a first copy too slow to finish, is
  replaced.
- **The copy to the NAS** starts once a download the gate passed has finished, best copy
  first, one per show at a time. Sonarr copies it into the show's folder and names it;
  it counts as on the NAS only when Sonarr records the import — for a season pack, of
  every episode it was grabbed for. One Sonarr leaves out because the library's copy is
  already as good is marked so. Any other copy that does not arrive is tried again over
  about two days, and then **Bring to NAS** appears on the Seedbox tab so you can try it
  yourself; one Sonarr refuses because the episode is still titled "TBA" waits until two
  days after it aired, when Sonarr will take it. Set `AUTO_COPY=false` in `site.env` to
  leave every episode on the seedbox until you press **Bring to NAS**.
- **Done downloads leave the seedbox.** Once a copy is on the NAS, the torrent and its
  files are removed (`REMOVE_AFTER_COPY=false` keeps them). The removed copy is still the
  one to beat, as far as the library still holds it: Sonarr grabbing that release again
  does not download it again, but if the library loses the episode within its week, or
  a worse file takes its place, it is fetched again.
- **Season folders are read the way Plex reads them.** Each episode goes into the folder
  Plex already files that season under, whatever it is called; a season the show does
  not have yet gets a folder named like its others ("Season 3", or "Season 03" where the
  show pads). A season Plex can only find by its file names — a release-named folder,
  `S03`, episodes loose in the show's folder, two folders for one season — is renamed to
  "Season N" on the way: its episodes and their subtitles move, and extras folders,
  files Plex does not list, and an episode in a season folder with another number stay
  put, as do Plex's optimized versions. Every move is written to an undo script
  (`season-undo-*.sh` in the service's data folder) before it happens, and an
  interrupted batch is finished on the next try. Sonarr is rescanned and keeps the
  release name each file was scored by, and no other import for that show starts until
  it has; Plex rescans the show, and once it has found a moved episode, a watched mark
  or resume point it dropped is put back. Show folders listed in `SEASON_SKIP` are never
  touched, and `SEASON_FOLDERS=false` leaves files where Sonarr puts them.
- **Your site bar decides where it searches** (once Prowlarr is set up — see below). The
  sites in the bar are matched to Prowlarr's indexers for them and tagged, and Prowlarr
  gives Sonarr exactly those; if none of them can search for TV, Sonarr keeps every indexer
  it had. Nothing is deleted or disabled, and other apps using Prowlarr keep what they had.
  Settings → Automatic shows what became of each site.
- **What counts as good.** Scores built from [TRaSH Guides](https://github.com/TRaSH-Guides/Guides)'
  formats: Dolby Vision (+10000) outweighs everything else put together, and so does 2160p
  (+3000); HDR (+1000) comes next, though a top release group with the best audio (up to
  +1200) can outscore it. Upscales, obfuscated names, AV1 and audio only in a dubbed
  language are refused; nothing below 720p is taken, and a suspiciously small "4K" is
  ignored.
- **It reads qBittorrent the way its window does.** Only a finished copy (every byte, no
  check running) is copied to the NAS; a torrent that stops after a check is restarted; one
  that errors is rechecked; checking or moving is never mistaken for being stuck.

### Set it up

Before you start: Sonarr running in Docker on the NAS (and Prowlarr, if you want your site
bar to decide where it searches), and your seedbox's download folder mounted into Sonarr's
container at `/seedbox/downloads/` — that is where episodes are copied to the NAS from.

1. In `local.env`, add `MAGNET_NAS_SSH` (your ssh login for the NAS) and `MAGNET_NAS_DIR`
   (the folder on the NAS to install the service into). Copy
   `nas/automatic/site.env.example` to `site.env` and fill in your seedbox, paths and
   services — `PROWLARR_URL` and `PROWLARR_CONFIG_FILE` included, if you use Prowlarr.
2. Run `nas/automatic/deploy.sh --token`. It copies the service to the NAS, starts it, and
   gives Magnet its token.
3. In Magnet, Settings → Automatic: the service's address, then **Send Magnet's Sign-In**,
   which hands the service your qBittorrent sign-in so it can pass downloads on.
4. On the NAS, in that folder: `python3 setup_sonarr.py --plan` to see what it will change,
   then the same without `--plan`. It points Sonarr at the gate (turning off Sonarr's other
   torrent clients and its own importing, so episodes reach the NAS only through Magnet's
   copy, which checks the files again first), sets up the scoring, switches to new
   episodes only, and moves the shows Sonarr already follows that are still airing onto
   Magnet's profile. It snapshots what it
   changes and prints the snapshot's path; `python3 rollback_sonarr.py <that file>` puts it
   back, leaving Magnet's scoring and gate in Sonarr, unused.

The scout's timings (`SCOUT_*`) are in `site.env`; run `deploy.sh` again after changing
them. For season folders, `deploy.sh` also mounts every TV folder that both Sonarr and
Plex see, at Sonarr's own paths — it reads them from the two containers, named by
`SONARR_CONTAINER` and `PLEX_CONTAINER` in `site.env`. For moves between volumes it mounts
every NAS volume the Files relay serves, at the relay's own `/queue/<Volume>` paths, read
from the relay's container; `MOVE_ACROSS_VOLUMES=false` leaves them unmounted and Files'
moves on one volume.

## Keyboard

| Keys | Does |
|---|---|
| ⌘1 / ⌘2 | Browser / Transfer |
| ⌃⌘S | Show or hide the qBittorrent pane |
| ⌘R | Reload what you are using — the page, Files (and the Automatic view showing), or qBittorrent when it has the keyboard; on a page still loading, stop it |
| ⌘[ / ⌘] | Back / Forward |
| ⌘T / ⌘W | New tab / close tab |
| ⇧⌘T | Reopen the last closed tab |
| ⇧⌘] / ⇧⌘[ or ⌃Tab / ⌃⇧Tab | Next / previous tab |
| ⌘L | Type in the address bar |
| ⇧⌘H | Home |
| ⌘, | Settings |
| ⌃⌘F | Full screen |
| In Files | ⌘↩ send, ⌘↑ up a folder, ⌘⌫ stop a transfer, ⌘F find, ⇧⌘F favorites, ⌘D add a favorite |

Files' keys act only while Files is showing; ⌘↩, ⌘↑ and ⌘⌫ also leave text fields alone.
The tab keys and ⌘L act only while Browser is showing.

## Settings

| Tab | For |
|---|---|
| **Sites** | Your home site, the sites in the bar, and a Firefox bookmark folder to fill the bar from |
| **Connection** | The proxy everything goes through — **required** — and its home-network address |
| **Torrent Client** | qBittorrent's address and sign-in: magnets, search plugins, the qBittorrent pane |
| **Files** | The Shuttle relay's address and token, and how many transfers it runs at once |
| **Automatic** | The automatic TV service, the seedbox sign-in it uses, the seedbox plan's size, which of your sites it can search, and its notifications |
| **Categories** | Your categories and each one's NAS folders, whether a download with a program in it is held, whether a torrent leaves the seedbox after copying, and how long it superseeds |
| **Downloads** | The shared folder direct downloads are filed into, and file hosts allowed to send them |
| **Mirrors** | Other addresses for sites that move, and FMHY's list |
| **Appearance** | Page zoom, and translating pages into this Mac's language |
| **Blocking** | Filter-list status |
| **About** | The version, the bundle id and the staging folder |

## MCP server

`mcp/magnet_mcp.py` gives an AI client (Claude Code, Claude Desktop) Magnet's tools,
46 of them, named `magnet_*`:

| Area | Tools |
|---|---|
| **Torrents** | List, files (and which of them download), add (magnet or URL, with a category), start, stop, recheck, set category, delete; search with qBittorrent's search plugins or the NAS's Prowlarr, then grab a result by id |
| **Files** | Volumes and free space; browse, search, stat, new folder, rename, move (across NAS volumes too, with its own list, stop, retry and clear), delete on the seedbox and NAS; copy as a transfer job; download a file to this Mac or upload one from it |
| **Transfers** | The queue; start, retry, cancel, dismiss; a job's log; verify a copy |
| **Automatic** | Overview, activity, look up and follow or unfollow shows, a show's page, search for an episode now, match a season, quality, suggestions, pause; categories (list, add, change, delete), held torrents (approve or replace), the seedbox plan's real room, where TV would put a download's episodes, the library |

It uses Magnet's own settings on this Mac (the Files relay's address and token, and the
NAS service's), so there is nothing to configure. qBittorrent and Prowlarr are reached
through the NAS service, which holds their logins, so neither password leaves the NAS.
It needs Python 3.10+ with the `mcp` package (2.x):

```bash
claude mcp add --scope user magnet -- python3 /path/to/x1337-app/mcp/magnet_mcp.py
```

Each tool is marked read-only, changing or destructive, so a client can ask before a
delete. Deletes on the seedbox and NAS are permanent.

## How it fits together

```
Browser ──────────────▶ your proxy ──▶ torrent sites
   └ magnets ─────────▶ qBittorrent on your seedbox
Files ────────────────▶ Shuttle relay on your NAS ──▶ seedbox / NAS / this Mac
Automatic TV ─────────▶ Magnet's service on your NAS ──▶ Sonarr ──▶ the gate ──▶ qBittorrent
```

## For developers

```
macapp/            the app: SwiftUI and AppKit, built with plain swiftc (no Xcode project)
macapp/shuttle/    Files
nas/fwd/           the forward proxy container
nas/automatic/     the automatic TV service
tools/             the filter-list converter and the tests
```

The filter lists are uBlock Origin's own (uBlock filters, privacy, badware, resource abuse,
quick fixes, unbreak) plus EasyList, EasyPrivacy and Peter Lowe's ad-server list.
`tools/tests/run.sh` runs the Swift test suites, the automatic TV service's Python tests, a
check that site probes go through the proxy, and a hygiene check that keeps personal
hostnames, paths and names out of the repository (your own patterns go in the gitignored
`tools/hygiene.local`). `--live` adds two suites that need network.

`python3 tools/hygiene.py install` adds the same check as a pre-push hook. It reads the lines
and the messages of exactly the commits being pushed, from every worktree, and refuses the
push if it finds something. A private list for all worktrees can live in `.git/hygiene/`
(`patterns`, and `titles` for messages only); the script's header says how.

## Licence

MIT. See [LICENSE](LICENSE).

Not affiliated with any of the sites this can be pointed at, nor with uBlock Origin,
qBittorrent, Sonarr, Prowlarr, Plex, FMHY or TRaSH Guides.

---

<p align="center">
  <img src="assets/app-icon.png" alt="The Magnet app icon" width="96">
</p>
