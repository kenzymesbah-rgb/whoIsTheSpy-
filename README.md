# Who Is the Spy? (Network Programming project)
Real-time bilingual (EN/AR, RTL) multiplayer social-deduction game.

## Run
    python server.py [port]        # Python 3.8+, no external packages
Open the printed `http://<LAN-IP>:8765` on every device (same Wi-Fi). For internet play, port-forward 8765 or use a tunnel (e.g. `ngrok http 8765`).

## Architecture
- `server.py`: raw TCP sockets (`socket`), thread per client, hand-written HTTP + WebSocket (RFC 6455) handshake/framing, JSON messages, rooms, game state machine, timers, scoring, disconnect/reconnect handling.
- `static/index.html`: HTML5/CSS3/JS single page, WebSocket client, bilingual UI.

## Protocol (JSON)
Client->Server: create, join, reconnect, start, ready, clue, chat, vote.
Server->Client: token, error, state (a *per-player* view: only the receiver's own secret word is included; spy/words only appear in `result`).

## Rules implemented
3-10 players, one random Spy, Spy gets related word, server-controlled phases (waiting, roles, clue, discussion, voting, results), turn/phase timers, clue can't contain own word, no self-vote, one vote only, tie -> revote among tied (second tie -> Spy escapes), scoring (+2 each player when Spy caught, +3 Spy when escaping), multi-round, no joining mid-round, reconnection via session token.
Extras beyond the SRS: avatars, countdown timers, ready-up, Arabic word set, auto host transfer, round abort when <3 players remain.
