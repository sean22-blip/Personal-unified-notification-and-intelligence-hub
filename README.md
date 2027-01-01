# Unified Hub

**One page on your own computer for the messages, events, tasks and lessons that need you.**

![Runs in Docker](https://img.shields.io/badge/runs%20in-Docker-1c6273)
![Windows and Linux](https://img.shields.io/badge/for-Windows%20%7C%20Linux-1c6273)
![AI offline or online](https://img.shields.io/badge/AI-offline%20or%20online-e0674a)
![Accounts are read-only](https://img.shields.io/badge/accounts-read--only-2e7d5b)

Unified Hub collects Gmail, Outlook, Telegram mentions, calendars and tasks in one dashboard that opens when you log in. An AI you choose marks what is urgent. For students, it also brings in new lessons from Moodle and turns each one into a summary and a quiz.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img alt="The Overview page: urgent messages on the left, the calendar and tasks on the right" src="docs/images/overview-light.png">
</picture>

<sub>All screenshots use made-up sample data.</sub>

**Jump to:** [Quick start](#quick-start) · [How it works](#how-it-works) · [Connect your accounts](#connect-your-accounts) · [Choose an AI](#choose-an-ai) · [Study](#study-with-moodle) · [Privacy](#privacy-and-security) · [Settings](#settings) · [Troubleshooting](#troubleshooting)

## What it does

| | |
|---|---|
| **Messages** | Shows Gmail, Outlook and the Telegram messages aimed at you. Ordinary group chatter is ignored. |
| **Priorities** | The AI pulls out what to do, the deadline and how urgent it is. |
| **Alerts** | Sends mentions to your phone at once and urgent email as soon as it is rated. The rest comes in one daily digest. |
| **Calendar and tasks** | Puts Google, Outlook and To Do beside tasks you add yourself. |
| **Study** | Fetches new lessons from the courses you pick, shows the PDF, and writes a summary and a quiz. |
| **Your choice of AI** | Runs offline for free, or online with your own key. You can watch it write. |

## Quick start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) on Windows, or Docker with the Compose plugin on Linux.

**1. Get the project.** Put it somewhere permanent, because the login shortcut points to it.

```
git clone https://github.com/sean22-blip/Personal-unified-notification-and-intelligence-hub.git unified-hub
cd unified-hub
```

**2. Install it.**

| System | Do this |
|---|---|
| Windows | Double-click `install-windows.cmd` |
| Linux | Run `bash install-linux.sh` |

**3. Look around.** The dashboard opens at <http://localhost:8000>, and again each time you log in.

To try it with sample data first, set `DEMO=1` in the `.env` file the installer made, then run `docker compose up -d`. Set it back to `0` for your own data.

Everything below is optional. Connect only what you use.

## How it works

The hub is one small Python app in a Docker container. Your browser, your accounts and your AI are around it.

```mermaid
flowchart LR
    subgraph accounts["Your accounts"]
        MAIL["Gmail and Outlook"]
        CAL["Calendars and tasks"]
        TG["Telegram"]
    end
    subgraph pc["Your computer"]
        subgraph browser["Your browser"]
            PAGE["Dashboard"]
            EXT["Extension"]
        end
        subgraph docker["Docker container"]
            HUB["Hub (FastAPI)"]
            DB[("SQLite and<br/>lesson files")]
        end
        LOCAL["Offline AI<br/>Bonsai 2, Ollama, LM Studio"]
    end
    MOODLE["School Moodle"]
    CLOUD["Online AI<br/>Gemini, Claude, OpenAI"]
    PHONE["Your phone"]

    MAIL -- "read every 5 min" --> HUB
    CAL -- "read every 5 min" --> HUB
    TG -- "live" --> HUB
    MOODLE -- "lessons, with your sign-in" --> EXT
    EXT --> HUB
    HUB <--> DB
    HUB <--> PAGE
    HUB <--> LOCAL
    HUB <-. "only if you choose it" .-> CLOUD
    HUB -- "Telegram bot" --> PHONE
```

The next three are **UML activity diagrams**. A filled circle is the start and a ringed one is the end. Rounded boxes are actions, diamonds are decisions or merges, thick bars are steps that run side by side, and text in `[brackets]` is the condition for taking that path. In the third one, the name in `(parentheses)` says who does the step.

### 1. When you log in

```mermaid
flowchart TD
    S@{ shape: f-circ } --> A([Run the Unified Hub shortcut])
    A --> F@{ shape: fork }
    F --> B{ }
    F --> D{ }

    B -- "[Bonsai 2 is set up<br/>and not running]" --> B1([Start Bonsai 2 in a small window])
    B -- "[else]" --> B2{ }
    B1 --> B2

    D -- "[hub is not answering]" --> D1([Start Docker if needed])
    D1 --> D2([Start the container and wait])
    D -- "[hub is running]" --> D3{ }
    D2 --> D3

    B2 --> J@{ shape: fork }
    D3 --> J
    J --> O([Open the dashboard])
    O --> T{ }
    T -- "[STUDY_AUTO_OPEN is 1]" --> T1([Open the Study page])
    T -- "[else]" --> T2{ }
    T1 --> T2
    T2 --> E@{ shape: framed-circle }

    class S dot
    class F,J bar
    classDef dot fill:#2a8299,stroke:#2a8299
    classDef bar fill:#2a8299,stroke:#2a8299
```

### 2. When a message arrives

```mermaid
flowchart TD
    S@{ shape: f-circ } --> F@{ shape: fork }
    F --> TG([Receive a Telegram message])
    F --> ML([Read Gmail and Outlook])

    TG --> Q1{ }
    Q1 -- "[ordinary group chatter]" --> IG([Ignore it])
    Q1 -- "[mention, reply, @everyone<br/>or direct message]" --> M1{ }
    ML --> M1

    M1 --> SV([Save it in the hub])
    SV --> Q2{ }
    Q2 -- "[sender is muted]" --> HD([Keep it off the dashboard])
    Q2 -- "[not muted]" --> SH([Show it on the dashboard])

    SH --> Q3{ }
    Q3 -- "[from Telegram]" --> AL([Alert your phone now])
    Q3 -- "[email]" --> M2{ }
    AL --> M2

    M2 --> AI([Ask the AI for the action,<br/>deadline and priority])
    AI --> Q4{ }
    Q4 -- "[answer is usable]" --> OK([Save the priority])
    Q4 -- "[AI is stopped or failed]" --> RAW([Keep the original text,<br/>mark it unprocessed])
    OK --> Q5{ }
    RAW --> Q5

    Q5 -- "[already alerted]" --> M4{ }
    Q5 -- "[high or unprocessed]" --> NOW([Alert your phone now])
    Q5 -- "[medium or low]" --> DG([Add it to the daily digest])
    NOW --> M4
    DG --> M4
    IG --> M4
    HD --> M4
    M4 --> E@{ shape: framed-circle }

    class S dot
    class F bar
    classDef dot fill:#2a8299,stroke:#2a8299
    classDef bar fill:#2a8299,stroke:#2a8299
```

Telegram mentions are sent **before** the AI looks at them, so a slow or stopped AI can never hide one. Phone alerts need the [Telegram bot](#connect-your-accounts). With no AI chosen, email goes straight to the digest.

### 3. When a teacher adds a lesson

```mermaid
flowchart TD
    S@{ shape: f-circ } --> X1(["(Extension)<br/>Look at eLearning every 30 minutes"])
    X1 --> X2{ }
    X2 -- "[signed out]" --> H0(["(Hub)<br/>Ask you to sign in again"])
    X2 -- "[signed in]" --> X3(["(Extension)<br/>Read the outline of your courses"])
    X3 --> H1{ }
    H1 -- "[lab, homework or exam]" --> H2(["(Hub)<br/>List it with the labs"])
    H1 -- "[new lesson]" --> X5(["(Extension)<br/>Download the lesson file"])
    X5 --> H3(["(Hub)<br/>Save the file and take out its text"])
    H3 --> H4{ }
    H4 -- "[no text, such as a scan]" --> H5(["(Hub)<br/>Show the file without a summary"])
    H4 -- "[has text]" --> A1(["(AI)<br/>Read it, in parts if it is long"])
    A1 --> A2(["(AI)<br/>Write the summary, then the quiz"])
    A2 --> H6(["(Hub)<br/>Drop broken questions, shuffle answers"])
    H6 --> Y1(["(You)<br/>Read the lesson and take the quiz"])
    H0 --> M{ }
    H2 --> M
    H5 --> M
    Y1 --> M
    M --> E@{ shape: framed-circle }

    class S dot
    classDef dot fill:#2a8299,stroke:#2a8299
```

Labs are never downloaded. Lessons that were there before you picked the course are only fetched when you ask. Otherwise a new course would download a whole term at once.

## Connect your accounts

All settings live in `.env`. **After each change, run `docker compose up -d`.** The **Connections** button on the page shows what works and explains what does not.

| Connect | You need | Time |
|---|---|---|
| Gmail | An app password | 3 min |
| Google or Outlook Calendar | The calendar's private link | 2 min |
| Outlook mail and To Do | A free Microsoft app registration | 10 min |
| Telegram mentions | An API ID from Telegram | 5 min |
| Alerts on your phone | A Telegram bot | 3 min |
| Google Tasks | A Google Cloud project | 10 min |

<details>
<summary><b>Gmail</b></summary>

1. Turn on 2-Step Verification for your Google account.
2. Make an app password at <https://myaccount.google.com/apppasswords>.
3. Add both lines to `.env`:

```
GMAIL_ADDRESS=you@gmail.com
GMAIL_APP_PASSWORD=your 16 letter app password
```

An app password opens your whole mailbox, so treat it like your real one. You can revoke it on the same page.

Gmail leaves the dashboard after 10 minutes so it stays tidy. Your real inbox is not touched. Press the bookmark on a message to keep it, or change `GMAIL_CLEAR_MINUTES`.
</details>

<details>
<summary><b>Google Calendar and Outlook Calendar</b></summary>

- **Google:** on the web, open *Settings*, your calendar, *Integrate calendar*, and copy the *Secret address in iCal format*.
- **Outlook:** on the web, open *Settings*, *Calendar*, *Shared calendars*, *Publish a calendar*, and copy the **ICS** link. A school account may hide this.

```
CALENDAR_LINKS=Personal|https://calendar.google.com/...ics, School|https://outlook.office365.com/...ics
```

Anyone with one of these links can see that calendar, so keep them private. New events can take a while to appear in a link.
</details>

<details>
<summary><b>Outlook mail, Outlook Calendar and To Do</b></summary>

Microsoft needs a free "app registration". A plain personal Outlook.com account can no longer make one, so use a school, work or Azure account.

1. Open <https://entra.microsoft.com>, then *App registrations*, *New registration*.
2. For supported accounts, choose *any organizational directory and personal Microsoft accounts*.
3. Add a redirect address. Platform: **Mobile and desktop**. Address: `http://localhost:8000/auth/microsoft/callback`.
4. Copy the *Application (client) ID* into `.env` as `MICROSOFT_CLIENT_ID`. There is no secret to copy.
5. Run `docker compose up -d`, open **Connections**, and press **Connect** beside Microsoft.

**"Need admin approval"** means your school only allows apps it has approved. Ask its IT team, or use the calendar link above and the Outlook shortcut in the sidebar.
</details>

<details>
<summary><b>Telegram mentions</b></summary>

1. Get an `api_id` and `api_hash` at <https://my.telegram.org> and put them in `.env` as `TELEGRAM_API_ID` and `TELEGRAM_API_HASH`.
2. Sign in once:

```
docker compose stop
docker compose run --rm hub python -m hub.telegram_login
docker compose up -d
```

When it asks for your phone, type your number with the country code.

This reads through your own account, so it sees every group you are in. Using a personal account this way carries some risk of Telegram limiting it. The hub only listens and never sends from your account.
</details>

<details>
<summary><b>Alerts on your phone</b></summary>

1. In Telegram, send `/newbot` to [@BotFather](https://t.me/BotFather) and follow the steps.
2. Open your new bot and press **Start**. Without this it cannot write to you.
3. Put the **whole** token, both halves with the `:` between them, in `ALERT_BOT_TOKEN`.
4. Leave `ALERT_CHAT_ID` empty if Telegram mentions are connected. Otherwise put your numeric Telegram ID there.

For alerts on the computer, press **Turn on alerts** in the sidebar.
</details>

<details>
<summary><b>Google Tasks</b></summary>

This uses Google's own sign-in, which also covers Gmail and Google Calendar. Clear the Gmail and calendar link settings if you use it, or you will see things twice.

1. At <https://console.cloud.google.com>, make a project and enable the *Gmail*, *Google Calendar* and *Google Tasks* APIs.
2. Set up *Google Auth Platform* as **External** and add yourself as a test user.
3. Create a **Web application** client with the redirect address `http://localhost:8000/auth/google/callback`.
4. Put the ID and secret in `.env` as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, run `docker compose up -d`, and press **Connect** in **Connections**.

While the Google project is in *Testing*, you have to sign in again every 7 days.
</details>

## Choose an AI

Open **AI** in the sidebar. Lessons and messages can use different AIs, or none. The same page shows what the AI is writing, word by word.

![The AI page: live progress on the left, and the AI chosen for lessons and messages on the right](docs/images/ai.png)

| | Offline | Online |
|---|---|---|
| **Examples** | Bonsai 2, Ollama, LM Studio, llama.cpp | Gemini, Claude, OpenAI, OpenRouter, Groq |
| **Cost** | Free | Free tier or pay per use, set by each company |
| **Your text** | Stays on your computer | Goes to that company |
| **Needs** | A computer that can run the model | Internet and your own key |

**To add one:** press **Add an AI**, pick the type, paste the key if it needs one, press **Find models**, choose a model, save, and press **Test**. Anything that speaks the OpenAI chat format works under *Something else*.

A good start is an offline AI for messages, because they are private, and either kind for lessons.

<details>
<summary><b>Set up Bonsai 2, and start it at login</b></summary>

Install [PrismML's Bonsai 2 demo](https://github.com/PrismML-Eng/Bonsai-demo), then point the hub at it in `.env`:

```
AI_URL=http://host.docker.internal:8080/v1
BONSAI_DIR=C:\Users\you\Bonsai-demo
BONSAI_MODEL=4B
```

It now starts in a small window when you log in. If it does not, `bonsai.log` in this folder says why. On Linux, `BONSAI_DIR` is a normal path such as `/home/you/Bonsai-demo`.
</details>

## Study with Moodle

![The Study page: courses on the left, and a lesson PDF filling the right side](docs/images/reader.png)

A small browser extension reads your school's Moodle with the sign-in you already have. The hub never sees your school password.

1. Open `brave://extensions`, `chrome://extensions` or `edge://extensions` and turn on **Developer mode**.
2. Press **Load unpacked** and pick the `extension` folder.
3. Sign in to eLearning in that browser.
4. In the dashboard, open **Study** and press **Connect eLearning**.
5. Press **Choose courses** and tick the ones you want.

| You can | How |
|---|---|
| Read with more room | **Hide list**, or **Full screen** and Esc to come back |
| Get a summary and quiz | They are written for new lessons. For older ones, press **Write a summary and quiz** |
| Fix a wrong guess | **This is a lab** moves a lesson to the labs |
| Remove a lesson or a course | Press **×**. **Removed** lets you put it back or delete it for good |
| Study without Moodle | Press **Add files**, or drag a PDF, PowerPoint, Word or text file onto the page |

> [!NOTE]
> Moodle records a lesson the extension downloads as opened by you, and your teacher can see that. Lesson files usually belong to the teacher, so check your school's rules before you send them to an online AI.

<details>
<summary><b>Use it with a different school</b></summary>

The project is set up for `https://elearning.cadt.edu.kh`. For another Moodle site, change the address in three places, then reload the extension:

- `MOODLE_URL` in `.env`
- `SITE` at the top of `extension/sync.js`
- `host_permissions` in `extension/manifest.json`

It is tested with one school's site. Others may be arranged differently, and **Add files** works everywhere.
</details>

## Privacy and security

**Your accounts are only read.** The hub does not send, delete or mark anything as read in Gmail, Outlook, Telegram or Moodle.

| What | Where it goes |
|---|---|
| Messages, events, tasks, lessons | A Docker volume on your computer |
| Passwords and keys | `.env` and the same volume |
| Text for an offline AI | Nowhere else |
| Text for an online AI | That company, and only for the job you gave it |
| Phone alerts | Through Telegram's servers |
| Usage statistics | None are collected |

- The page only answers on your own computer (`127.0.0.1`), and it refuses other host names and changes that other websites try to make.
- Each key is sent only to its own service, and the page never shows a saved key.
- The container runs without root and with no extra system rights.
- **The volume and `.env` are not encrypted.** Lock your computer, and never commit `.env`. This repo already ignores it.
- AI can be wrong. Check important facts in the lesson and real deadlines in the message.

## Settings

Every setting is optional. `.env.example` has the full list with comments.

| Setting | Default | What it does |
|---|---|---|
| `TZ` | `Asia/Phnom_Penh` | Your time zone |
| `HUB_PORT` | `8000` | The port of the page |
| `SYNC_MINUTES` | `5` | How often mail, calendars and tasks are read |
| `DEMO` | `0` | `1` shows sample data |
| `GMAIL_CLEAR_MINUTES` | `10` | When Gmail leaves the dashboard. `0` keeps it |
| `DIGEST_HOUR` | `8` | The hour of the daily digest |
| `STUDY_AUTO_OPEN` | `1` | `0` stops Study opening after the dashboard |
| `HUB_BROWSER` | | `brave`, `edge` or `chrome`. Use the one with the extension |
| `MOODLE_URL` | CADT eLearning | Your school's Moodle |

## Troubleshooting

| Problem | Try this |
|---|---|
| A change in `.env` did nothing | Run `docker compose up -d` |
| New code did nothing | Run `docker compose up -d --build`, then reload the page |
| Phone alerts: "chat not found" | Press **Start** in your bot, and check `ALERT_BOT_TOKEN` has both halves |
| "Signed out of eLearning" each morning | Closing the browser can end the sign-in. Turn on *Continue where you left off* in its startup settings |
| The dashboard opens in the wrong browser | Set `HUB_BROWSER` |
| An online AI is very slow | Its free tier may be busy. Pick a smaller model, such as one with *lite* in the name |
| Bonsai 2 does not answer | Read `bonsai.log`, then open the Unified Hub shortcut again |
| No summary for a lesson | Scanned pages and videos have no text to read |
| Port 8000 is taken | Set `HUB_PORT`, and change the port in any redirect address |
| Something else | Run `docker compose logs --tail 50` |

**To remove it**, run `uninstall-windows.cmd` or `bash uninstall-linux.sh`.

## For developers

```
hub/            the app
  app.py          routes and the security checks
  engine.py       background work: reading, alerts, digest, AI queue
  feeds.py        Gmail, Google, Microsoft and calendar links
  chat.py         Telegram listener
  bridge.py       what the extension sends: outlines, files, lab detection
  study.py        summary and quiz steps, and the checks on them
  ai.py, ais.py   talking to any AI, and the list of AIs
  store.py        SQLite tables
  static/         the page: plain HTML, CSS and JavaScript, no build step
extension/      the Moodle reader for Brave, Chrome and Edge
autostart/      what runs at login on Windows and Linux
seed/           tasks added on the first run. Edit or empty it before installing
tests/          run them with the commands below
```

```
pip install -r requirements.txt pytest
python -m pytest tests
```

Built with [FastAPI](https://fastapi.tiangolo.com), [Telethon](https://docs.telethon.dev), [pypdf](https://pypdf.readthedocs.io), [icalendar](https://icalendar.readthedocs.io) and SQLite. The fonts are Instrument Sans and Noto Sans Khmer, under the licences in `hub/static/fonts`.

## Limits and what is next

- **Discord is not supported.** A bot only sees servers that invite it, and automating a personal account breaks Discord's rules.
- **LinkedIn** is covered only by the emails it sends you.
- A file the teacher **replaces** inside an old lesson is not noticed yet.

- [x] Telegram mention and reply alerts
- [x] Offline AI for priorities and deadlines
- [x] Gmail, calendars, tasks and the daily digest
- [x] Moodle lessons with summaries and quizzes
- [x] Any offline or online AI
- [ ] School Outlook mail, once the school approves the app
- [ ] Notice replaced lesson files
- [ ] Practise the quiz questions you got wrong

## Thanks

The layout of this README was shaped by reading [Glance](https://github.com/glanceapp/glance), [Homepage](https://github.com/gethomepage/homepage), [Dashy](https://github.com/Lissy93/dashy) and [Moodle Buddy](https://github.com/marcelreppi/moodle-buddy). All are worth a look if you want a homelab dashboard or only need Moodle downloads.
