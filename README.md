# 📡 Personal-unified-notification-and-intelligence-hub

**One place that watches your channels, catches every attempt to reach you, and tells you what matters.**

![Status](https://img.shields.io/badge/status-planning-orange)
![AI](https://img.shields.io/badge/AI-Bonsai%202%20(local)-blue)
![Cost](https://img.shields.io/badge/cost-free-brightgreen)

> A free filter and alert layer between you and everything coming in, powered by a local agent running on [PrismML's](https://prismml.com) Bonsai 2.

---

## ✨ Features

| Feature | What it does |
|---|---|
| 🔔 **Mentions** | Catches your username, `@anyone`, `@everyone` and `@here`, and shows the group and channel it came from |
| 📬 **Email** | Collects Outlook mail, including LinkedIn notification emails |
| 🧠 **Highlights** | Pulls out the sender, action needed, deadline and priority |
| 🔒 **Local AI** | Bonsai 2 runs on your own hardware, with no AI API costs |

## ⚙️ How it works

1. **Listen.** Connectors wait for new Telegram messages, Discord messages and emails.
2. **Filter.** Group chatter without a mention is ignored. Every mention and every email goes through.
3. **Alert.** Mentions are sent to you straight away, so a slow or failed AI step can't hide them.
4. **Analyze.** The local agent asks Bonsai 2 for the sender, action, deadline and priority.
5. **Store.** Results are saved in a local database.
6. **Notify.** High-priority emails alert you now. The rest wait for a daily digest.

## 🔀 UML activity diagram

```mermaid
flowchart TD
    Start(( )):::start --> Fork[" "]:::bar
    Fork --> TG([Listen to Telegram])
    Fork --> DC([Listen to Discord])
    Fork --> EM([Check Outlook inbox])

    TG --> Join[" "]:::bar
    DC --> Join
    EM --> Join

    Join --> New([Receive new item])
    New --> Type{Email?}

    Type -- No --> Mention{Mentions me?}
    Mention -- No --> Ignore([Ignore])
    Mention -- Yes --> Instant([Send instant alert with channel name])

    Type -- Yes --> Analyze
    Instant --> Analyze([Analyze with Bonsai 2])

    Analyze --> OK{Analysis worked?}
    OK -- No --> Raw([Keep original text and mark unprocessed])
    OK -- Yes --> Save([Save summary to SQLite])

    Raw --> Priority
    Save --> Priority{High priority or unprocessed?}
    Priority -- Yes --> Now([Send summary now])
    Priority -- No --> Digest([Add to daily digest])

    Ignore --> Stop(((" "))):::start
    Now --> Stop
    Digest --> Stop

    classDef start fill:#222,stroke:#888
    classDef bar fill:#222,stroke:#888,min-width:200px
```

*The diagram shows the path of one incoming item. The listeners keep running.*

## 🧰 Tools

| Part | Tool | Notes |
|---|---|---|
| Language | Python | Connects all the parts |
| AI model | Bonsai 2 | Start with a small size and move up if your hardware allows |
| Model server | PrismML's `llama.cpp` fork | Local API, by default at `http://localhost:8080/v1` |
| Telegram | Telethon | Reads your groups through your own account |
| Discord | discord.py | Needs a bot invited by a server admin, with Message Content intent |
| Email | Microsoft Graph API | Read-only access (`Mail.Read`) |
| Storage | SQLite | A single local file |
| Alerts | Telegram Bot API | Sends alerts to your phone |

## ⚠️ Good to know

- **LinkedIn** is covered through the notification emails it sends to your Outlook inbox. This project doesn't read LinkedIn directly.
- **Discord** coverage is limited to servers where the bot is allowed. Automating your personal account breaks Discord's rules.
- **Privacy:** AI processing stays on your machine, but alerts sent through Telegram pass through Telegram's servers.
- **Secrets:** keep tokens in a `.env` file and add it to `.gitignore`.

## 🗺️ Roadmap

- [ ] Run Bonsai 2 locally and test the summary prompt
- [ ] Telegram mention alerts
- [ ] Outlook email collection
- [ ] Discord connector
- [ ] Daily digest
