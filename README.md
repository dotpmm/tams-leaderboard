# TAMS 2026 : Live Leaderboard

The Amateur Manager & Scientist (TAMS) is PES University's flagship national fest for students of Grades 8 to 12, held every year at the RR Campus in Bengaluru and built around the idea that science and management belong in the same room. TAMS 2026, the fourth edition held on 29 August 2026, brought together over 9,500 students from 400+ schools across 46 cities and 19 states to compete in 21 events. This repository is the centralized leaderboard that ran the show: it collected scores from volunteers at every event, ranked participants and teams in real time, and pushed those rankings simultaneously to students' phones, campus projectors, and screens across the campus, right up to the final school rankings for the rolling trophy.

## What it did

TAMS ran 21 very different events at once, spread across buildings, floors, and rooms, with prizes and placements decided through multiple rounds and stages. The leaderboard was the single source of truth for all of it.

- **One live board for every event.** Each event had its own leaderboard, updated the instant a volunteer entered or edited a score. No refresh, no polling! every open phone and screen changed together.
- **Phones for everyone.** The public page was designed mobile-first, with event tabs, posters, descriptions, venues, and rank highlights, so a student or visitor could pull up any event's standings on their phone while standing in a corridor.
- **Campus screens and projectors.** A dedicated full-screen signage mode ("gridboard") drove TVs, projectors, and monitors around the venue, cycling through what the organisers wanted visible at any moment.
- **Per-event moderators.** Volunteers log in to a focused dashboard for the event they were assigned to. They can add, update, rename, or delete entries, search the registration list by typing a name, and have the participant's school filled in automatically. They can't touch any other event.
- **An admin cockpit.** Organisers manage moderator accounts, reset passwords, suspend access, change event venues and the header text, and see every action taken in a full audit log.
- **Showtime controls.** Organisers can drive any screen or group of screens into the right state: next event with a countdown, current event, single or multi-event leaderboard, winner podium, event trailers, break screen, custom announcement, or the final school standings for the rolling trophy — and broadcast changes to dozens of screens at once.
- **Built for a chaotic day.** Live reconnects, connection monitoring, heartbeats, scheduled screen transitions, and Redis-backed multi-node sync kept everything consistent even when the campus Wi-Fi misbehaved.

## Under the hood

- **Backend:** Python 3.13, FastAPI, WebSockets, SQLAlchemy (async) with PostgreSQL, Redis pub/sub for real-time fan-out across nodes.
- **Frontend:** HTML, CSS, and vanilla JavaScript - three surfaces: the public leaderboard, the moderator/admin dashboards, and the gridboard signage display.
- **Security & operations:** Session-based auth with PBKDF2 hashing, login rate limiting, same-origin checks on mutations, security headers, per-event authorization, full audit logging, structured JSON state logs for screen changes, and a script for seeding moderator accounts.
- **Tooling & deployment:** Docker and Docker Compose, `uv` for dependency management, Python scripts for converting event/grid data and extracting spreadsheets.
- **Open source stack:** FastAPI, Starlette, SQLAlchemy, asyncpg, Redis, PostgreSQL, Uvicorn, Pydantic.

## License

[MIT](LICENSE)
