<p align="center"><img src="docs/images/banner.png" alt="Pageon banner" width="100%"></p>

<h1 align="center">🎮 Pageon Studio</h1>

<p align="center">
<b>Drop in a Call of Duty Mobile recording, get 2 YouTube Shorts + 1 full video, edited, thumbnailed, titled and scheduled.</b><br>
Runs 100% on your own Windows PC: no paid AI, no subscriptions, no cloud server.
</p>

<p align="center">
<img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
<img alt="Flask" src="https://img.shields.io/badge/Flask-local%20app-000000?logo=flask">
<img alt="FFmpeg" src="https://img.shields.io/badge/FFmpeg-video%20engine-007808?logo=ffmpeg&logoColor=white">
<img alt="YouTube Data API" src="https://img.shields.io/badge/YouTube%20Data%20API-v3-FF0000?logo=youtube&logoColor=white">
<img alt="Windows" src="https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?logo=windows&logoColor=white">
</p>

<p align="center"><img src="docs/images/home.png" alt="Pageon Studio home screen" width="90%"></p>

## 🆕 25 Dec 2026

- **Sniper beat montage** (the new default full video) - every shot lands on a beat of the song, no filler, up to
  3.5 min. Put no-copyright tracks in `assets/music/` (YouTube Studio → Audio Library), or the app makes its own.
- **Shorts from what got views** - 15 / 20 / 30 s, 3 a day; S&D recordings give one-round Shorts only, taken from
  the game's real rounds.

## 🆕 What's new in Pageon Studio 2.0 (15 Dec 2026)

- **Moment brain** - every fight gets a kind: 💥 nade / molotov wipe (heard by its explosion sound), 🔥 rampage
  (5+ in one life), ⚡ multi-kill, 🎯 sniper, 🔪 knife, 🧠 clutch (saves, low HP), 👑 took their best player, 😤 revenge -
  from all 15 medals the game shows. Each gets a "would you stop scrolling" score; walking and deaths score zero.
- **New Short styles** - Nade / molotov wipes (made first whenever a nade wipe is found), Clutch moments, Revenge tour.
- **Moment reel** (plan page) - the 12 best moments by kind; ▶ watch, ✕ Skip, then **↻ Re-pick Shorts** (a second, no re-scan).
- **Edit look** (plan page) - ✨ App picks · 🎮 Clean · ⏩ Velocity · 😂 Meme, one click for the whole plan.
- **Learning loop** - every upload is remembered in `video_ledger.json`; every 6 h the app reads the views and puts the
  Short style that works best on your channel first. **📈 This week on YouTube** on Home shows views, best / worst Short, tip.
- **Titles never repeat** - a Short's title comes from what is in it ("6 Kills, One Nade 💥") and never reuses a title
  the channel already has.
- **What to make** switches on the Make page; Shorts are never padded with walking or deaths.

## ✨ What it does

| | |
|---|---|
| 🎯 **Finds the real kills** | Reads the game's own pop-ups ("Headshot", "Double Kill", "Long Shot"…) and ranks multi-kill streaks first |
| ✂️ **Edits like a channel editor** | Shorts of exactly 30 / 45 / 60 s with the kill in the first 2–3 s, plus an 8–12 min montage. Beat-synced cuts, slow-mo, an animated avatar that reacts to kills and deaths, and green-screen memes keyed in at the right moments |
| 🖼️ **Unique thumbnails, every time** | 3 thumbnails per Short (5 designs × 6 colours × 3 moods) that never repeat recent looks, plus a 4-thumbnail maker for long videos |
| 📝 **SEO done for you** | Titles, descriptions, tags, a pinned comment and a "Road To 1K #N" Shorts series with an end card |
| 🗓️ **Smart scheduling** | Posts at US prime time, shown in India time. Every day gets a video, everything goes live within 2 days, and it falls back to India prime time when no US slot fits |
| ☁️ **Self-healing uploads** | Resumable uploads with retries, quota-aware waiting, a YouTube processing watcher, and automatic re-upload of stuck videos |
| 🛡️ **Always on** | A background guardian keeps the Studio running, restarts it if it freezes, and updates it when idle |

## 🧭 One straight line

**① Recording → ② Check the plan → ③ Making → ④ Upload & schedule → ⑤ Finish**: one big button per step.

<p align="center">
<img src="docs/images/make-videos.png" alt="Make videos" width="49%">
<img src="docs/images/thumbnail-maker.png" alt="Thumbnail maker" width="49%">
</p>
<p align="center"><img src="docs/images/channel.png" alt="Channel page" width="90%"></p>

## 🏗️ How it works

<p align="center"><img src="docs/images/architecture.png" alt="Architecture" width="95%"></p>
<p align="center"><img src="docs/images/user-flow.png" alt="User flow" width="95%"></p>

**Built with:** Python · Flask · FFmpeg · OpenCV + OCR (kill detection) · Pillow (thumbnails) · yt-dlp (meme search) ·
YouTube Data API v3 (OAuth 2.0, resumable uploads)

> **Not in this repo:** YouTube keys and sign-in tokens, recordings, finished videos, downloaded memes, music and sound
> effects, and game art. Add your own `youtube_client_secret.json` (see *Connect YouTube* below) and your own sounds in
> `assets/starter_pack/`. The Memes tab downloads memes for you.

> 📈 How to grow the channel: read **`GROWTH_PLAN.md`**.

---

## 🛟 If something looks wrong (read this first)

The Studio fixes most problems **by itself**. What you see, and what to do:

| You see | What it means | What to do |
|---|---|---|
| ⏳ "Reconnecting to Pageon Studio…" | it is restarting (update or crash) | nothing - it comes back in < 1 min |
| 🔴 red bar "YouTube sign-in expired" | Google signs you out about once a week | click **Reconnect YouTube**, sign in with your channel's Google account, tick all boxes. Waiting uploads then go by themselves |
| ⏳ "YouTube is still processing it" | YouTube is working on the video | nothing. It is checked every 10 min |
| "Upload didn't finish: Internet dropped…" | the internet cut out | nothing - it tries again by itself every 20 min (4 times) |
| "…daily upload limit…" | YouTube lets this app upload ~6 videos a day | nothing - it uploads again by itself after **1:30 PM India** |
| ⚠ "YouTube has not started processing it…" | YouTube got stuck on that copy | nothing - after 1 h (Short) / 2 h (long video) it uploads a new copy by itself (same title + time) and deletes the stuck one. Or press **↻ Upload again** |
| 🧹 Finish is not showing | YouTube is still processing a video | wait - Finish appears when every video is ready (so files are never deleted too early) |
| The window doesn't open | the PC just started | wait 30 s and click the icon again |
| Nothing works at all | very rare | restart the laptop. The Studio starts by itself with Windows |

**Memes (ON):** the Studio edits like a channel editor. In every **Short**, right after a kill (never in the first 3 s
or under the end card), one meme takes over the top panel for ~2 s with its sound while the gameplay keeps running.
In the **long video**, a meme pops up in the bottom-right corner over the live gameplay (green removed, with sound) at
your deaths (fail memes), multi-kills (Sigma / Rock / Deal-with-it) and big kills - about one a minute, never the
same meme twice in a video, and memes from recent videos are avoided. Add memes in the **Memes** tab (🔎 Find memes);
delete any you don't like. Switch them off with **"Use these memes in my videos"** (Memes tab) or write
*"no memes"* in your request. Internet memes can get a copyright claim (the video stays up; ad money may go to the owner).

**Thumbnails:** every Short gets **3 different thumbnails** (5 designs, 6 colours, your 3 faces, new words each time;
the app remembers recent looks so they don't repeat). The first one is used; click another one on the card to switch
(it changes on YouTube too).

**Fewer sign-ins (optional, 2 min):** Google Cloud console → project "Pageon Studio" → Google Auth Platform →
Audience → **Publish app** → Confirm. Then the YouTube sign-in no longer expires every week (Google may show an
"unverified app" screen once when you connect - click Advanced → Go to Pageon Studio).

**Settings you may want to change** (`config.yaml`, open with Notepad, save, done - the Studio picks it up):
`schedule: shorts_per_day` (Shorts spread evenly, ~9 h apart at 2 a day), `window_hours` (a new video goes live
within this many hours, at the best viewer hour - checked against everything already scheduled/posted on YouTube), `series: name` ("ROAD TO 10K" after 1,000 subs).

---

## ⭐ Every day (about 10 minutes of your time)

1. **Record** CODM on your iPhone: Control Center → **Screen Recording** (Do Not Disturb on). 1–2 hours is fine.
   **Plug in the laptop charger** before making videos (on battery Windows slows everything 3–4×).
2. **Copy** the video into the **`input`** folder (cable → Apple iPhone → DCIM, or the free **LocalSend** app).
3. Open **Pageon Studio** → **Make videos from my recording** → **Start** → choose the recording.
   The bar at the top always shows where you are: **① Recording → ② Check the plan → ③ Making → ④ Upload → ⑤ Finish**.
4. **What to make** - your switches, the app makes exactly this (it remembers your last choice):
   video type · how many Shorts (or none) · Short length (30 / 45 / 60 s, pick one or more) · a style for
   each Short (or "App picks") · full video on/off + minutes · "never show my deaths".
   Shorts are filled with kills only: if there isn't enough action for the length, the Short ends early
   instead of showing walking or deaths.
   **Anything else?** (optional) - write it in words, e.g. *"2 shorts, one long shots, one most kills without
   dying, 45 or 60 sec"*. Your words move the switches; if you only ask for Shorts, there is no full video.
   Press **🔍 Find my best kills**.
5. **② Check the plan**: you see what will be made (2 Shorts + 1 video). Press **✅ Make my videos**.
   (Want other moments? Open "Change the plan" - optional.) While videos are being made the app shows **one
   progress screen only** (you can minimise it). When it is done it opens **My videos** by itself.
6. **My videos** → watch → **⬆ Upload & schedule** (or **⬆ Upload & schedule all** at the top of the folder).
   It uploads one by one and schedules each at the best time for US viewers. Title, description, time,
   delete etc. are under **More options** - you normally don't need them.
   - **🎨 Change thumbnail** on any video → Thumbnails tab: pick a style (or get a surprise mix), your face,
     your words → **✔ Use**. If the video is already on YouTube, the thumbnail changes there too.
   - **📸 Instagram** on a Short copies a Reels caption and opens instagram.com.
   - **💬 Pin comment** (after it's uploaded): copies a question + "next part" line and opens the video.
     Paste it as a comment → ⋮ on your comment → **Pin**. Replies push the video to more people.
   - **Related video** (in YouTube Studio, on each Short → Details): pick your latest long video. Shorts viewers
     who tap it often subscribe.
   - **🗑 Delete video** removes it from this PC (YouTube copies stay).
7. **🧹 Finish** (Home → What's next, or the top of the folder in My videos): once every video is on YouTube,
   it deletes the recording + the made video files from this PC. Your videos on YouTube stay. Ready for the next one.

**Post times:** chosen for **US viewers** (6 PM New York for Shorts, 7 PM for the long video) and shown in
**India time** first, e.g. *"Sat 12 Dec, 4:30 AM India · Fri 6:00 PM New York"*. Every US day gets one video
before any day gets a second, so the channel posts **every day**. It also counts what is already scheduled on YouTube.

**Pageon Studio is always running.** It starts with Windows and works in the background (making, uploading) whether
the window is open or not. The desktop icon just opens the window - click it once, any time. ✕ only closes the
window. If it ever crashes or freezes it restarts by itself within a minute, and after an update it switches to the
new version by itself when nothing is being made. (To stop it starting with Windows: delete
"Pageon Studio (background)" from the Startup folder - Win+R → `shell:startup`.)

**What the editing does by itself:** reads CODM's own kill pop-ups ("Double Kill", "Headshot"...), throws away
the pre-match warm-up, killcams and lobby; Shorts open with a confirmed kill in the first second, many kill clips
cut together, slow-mo only on the best one, game sound loud and music at 15%.

**Shorts series ("ROAD TO 1K #7"):** every Short gets the next number (top panel + title), and its last ~1.6 s say
"ROAD TO 1K #8 NEXT / SUBSCRIBE TO FOLLOW THE CLIMB". People subscribe to follow a series. Numbers never repeat
(kept in `series.json`; a Short deleted before upload gives its number back). At 1,000 subs: `config.yaml` →
`series` → `name: "ROAD TO 10K"` (it starts again at #1). Turn it off with `enabled: false`.

**Thumbnails tab - styles:** Mythic showcase (your gun screenshot, glowing), Holding the gun, Hero close-up,
Big number ("25 KILLS"), Item card, Split panel, Loadout, Shorts 9:16. Every time a different mix.
**My guns:** type the gun name, then **⬆ My gun screenshot** (armory/inspect screenshot from the game) - it is saved
in `assets\guns\`, and every future video with that gun gets the showcase thumbnail automatically.

**Memes tab:** **🔎 Find memes** (pick a mood, or type your own search like *"someone is killing me"*): the app
finds short GREEN-SCREEN memes on YouTube, removes the green while editing and puts the meme over your own gameplay
at the funny moment. Switch **"Use these memes in my videos"** on to use them (internet memes can get a copyright
claim - delete any you don't like). Your own meme files can go in the `MEMES\<mood>\` folders too.

**Long-video intro voice:** `assets\intro_voice.m4a` (now an AI voice). Record your own on the iPhone and replace the
file any time - the avatar's lips follow it. The words on screen are in `config.yaml` → `intro_lines`.

**Your avatar** lives in `assets\avatar\` (idle, talk, hype, shocked, laugh + extra versions like hype2.png).

**YouTube sign-in** expires about **once a week** (Google "Testing" mode): Channel → **Connect** again.
**Custom thumbnails** need a one-time phone check at **youtube.com/verify**.
**Never click "Start free / $300"** in Google Cloud. The YouTube key is free and needs no card.

---

## Start

1. First time only: double-click **`SETUP.bat`**. It installs everything and puts a **Pageon Studio** icon on your Desktop.
2. Double-click **Pageon Studio** on the Desktop.
3. The home screen has 3 choices:

| 📤 Upload video | 🎨 Thumbnail maker | 🔗 Paste live link |
|---|---|---|
| Choose your recording | Type the gun + words | Paste the link of your finished live stream |

## Making videos (Upload video or Paste live link)

1. **Your recording**: click and choose the file (it stays where it is; 1–2 hours is perfect), or paste your stream link.
2. **Tell me how to make it**: write it like you'd tell an editor, for example:
   *"funny video with memes, 2 shorts, around 10 minutes, I used AK117, more slow motion"*
   The **I understood** chips show exactly what the app will do. Words it understands:
   - type: `funny`, `ranked highlights`, `montage`, `loadout` / `gunsmith`
   - `1 short` / `2 shorts`, `10 min` / `8-12 minutes`, `only shorts`
   - a gun name (AK117, Fennec, DL Q33, …), `no music`, `no memes`, `no captions`, `more slow motion`, `only kills`
3. **Safety**: keep **Copyright-safe mode** on. Then only the app's own sounds and beat are used (made by the app, no copyright).
4. Press **🔍 Analyze my gameplay**. The app watches the whole recording and finds kills, multi-kills, deaths and reactions. This is about 2 min per 10 min of gameplay, so a 1-hour recording takes about 12 minutes.
5. **Your plan** opens:
   - **Copyright check**: green = safe. It warns you about memes/music you added yourself, and stops you if a link is from someone else's channel.
   - **Shorts**: the 2 best moments. Click a picture to watch it, or pick a different moment.
   - **Full video**: every moment as a picture. ✓ = in the video. Click to watch, untick what you don't like, tick extra moments.
6. Press **✅ Approve & make my videos**. Nothing is made before this.
7. **My videos**: watch them, choose a title and one of the 3–4 thumbnails, then approve and schedule (or **📋 Copy text** and upload in YouTube Studio).

## Thumbnail maker

1. Type the gun (e.g. `AK117`) and press **Find**. The app searches the Call of Duty wiki and picks a **clean render** of the gun for the item card / cut-out, plus a **first-person shot** for the background. Click **GUN** or **BG** under any picture to change it.
2. Or use your own pictures: **My gun screenshot** (e.g. from the Gunsmith screen; the app cuts the gun out automatically), **My background**, **Background from my recording**, or a **Character** cut-out.
3. Big words: 2–3 words max (`NO RECOIL`, `1 VS 5`, `BROKEN`). Choose a corner tag (`NEW`, `META`…), card colour, bullet points and accent colour.
4. **Make 4 thumbnails**: Hero close-up, Item card, Split panel and Loadout. The phone preview shows how small they really look in the YouTube app.
5. **Save**, or **Use for video…** to set it as the thumbnail of a finished video.

Full videos also get these thumbnails automatically, made from their best moment and the gun you named.

## Links (your live streams)

- Paste the link **after the stream has ended**. If YouTube is still processing it, the app tells you to wait (usually 1–6 hours).
- Only use **your own** streams. The copyright check compares the channel with `my_channels` in `config.yaml`.
- If YouTube says *"confirm you're not a bot"*: open ⚙ Settings and turn on **"Use my Pageon Chrome login if YouTube blocks a link download"**. It is off by default: when on, the app reads your YouTube login from the Pageon Chrome profile on this PC (the `browser-profile` folder) and uses it only for that download. Never share or upload the `browser-profile` folder.
- You can always download your stream yourself in YouTube Studio (⋮ → Download) and use **Upload video**.

## Copyright: what the app does and doesn't check

| | |
|---|---|
| ✅ checked | gameplay source (your recording / your channel), music, every sound effect, meme image and meme video |
| ✅ removed | menus, lobby and victory screens (only gameplay is used) |
| ⚠ you must check | no Spotify / YouTube music playing while you record. The app can't remove music that is inside your recording |

## Connect YouTube (optional, one time, free)

To upload and schedule straight from the app, follow these steps. Without this, use **📋 Copy text** and upload in YouTube Studio.

1. <https://console.cloud.google.com/> → sign in with the channel's Google account → create a project `Pageon Studio`.
2. **APIs & Services → Library** → **YouTube Data API v3** → **Enable**.
3. **OAuth consent screen** → *External*, add your Gmail as a test user → **Publish app**.
4. **Credentials → Create credentials → OAuth client ID → Desktop app** → download the JSON, rename it to **`youtube_client_secret.json`**, and put it in this folder.
5. In the app, open **Channel** and click **Connect**. Google shows "hasn't verified this app", which is expected: click *Advanced → Go to …*.

New API projects can only upload as **private** until Google approves the free audit form: <https://support.google.com/youtube/contact/yt_api_form>.

## Settings (`config.yaml`)

Channel name, your channel handle (`my_channels`), number of Shorts, full-video length, posting times (set for the US evening) and music volume.
Put no-copyright music (YouTube Audio Library) in `assets/music/` if you want your own tracks.

## Folders

`input/` your recordings · `output/<date>/` finished videos · `output/thumbnails/` thumbnails · `MEMES/` your memes (skipped in copyright-safe mode) · `assets/` built-in sounds, fonts · `work/` temporary files (safe to delete) · `branding/` logo & banner

## Intro voice (natural, offline)

Pageon's voice in the long-video intro and in Shorts is **Kokoro** (free, Apache-2.0, runs on this PC).
On a new PC: `pip install kokoro-onnx soundfile`, then put these two files in `assets/voice/`:
- https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
- https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin

Change the voice in `config.yaml` -> `long_video.voice` (am_michael, am_adam, am_puck, am_echo...).
Without these files the videos still work: the intro shows its words on screen, with no voice.
