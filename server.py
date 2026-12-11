"""Who Is the Spy? - TCP socket server with a hand-written WebSocket layer.
Run: python server.py [port]   (default 8765). Serves static/index.html and WebSocket on the same port."""
import socket, threading, json, random, hashlib, base64, struct, os, time, string, sys

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
HERE = os.path.dirname(os.path.abspath(__file__))
WORDS = {
 "en": [("Apple","Pear"),("Coffee","Tea"),("Lion","Tiger"),("Pizza","Burger"),("Guitar","Violin"),("Doctor","Nurse"),
        ("Beach","Desert"),("Football","Basketball"),("Train","Bus"),("Moon","Sun"),("Pyramid","Sphinx"),("Chocolate","Candy")],
 "ar": [("تفاحة","كمثرى"),("قهوة","شاي"),("أسد","نمر"),("بيتزا","برجر"),("جيتار","كمان"),("طبيب","ممرض"),
        ("شاطئ","صحراء"),("كرة القدم","كرة السلة"),("قطار","حافلة"),("قمر","شمس"),("هرم","أبو الهول"),("شوكولاتة","حلوى")]}
T_ROLES, T_CLUE, T_DISC, T_VOTE = 20, 30, 60, 30
LOCK = threading.RLock()
ROOMS, SESS = {}, {}   # code -> Room, token -> Player

class Player:
    def __init__(s, name, sock):
        s.id = os.urandom(4).hex(); s.token = os.urandom(12).hex(); s.name = name
        s.sock = sock; s.slock = threading.Lock(); s.score = 0; s.av = 0; s.room = None; s.left = False
    def send(s, obj):
        sock = s.sock
        if not sock: return
        data = json.dumps(obj, ensure_ascii=False).encode(); n = len(data)
        h = b"\x81" + (bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n))
        try:
            with s.slock: sock.sendall(h + data)
        except OSError: pass

class Room:
    def __init__(s, code, lang):
        s.code, s.lang, s.players, s.host = code, lang, [], None
        s.reset(); s.phase = "waiting"
    def reset(s):
        s.phase, s.gen, s.deadline = "waiting", 0, 0
        s.words, s.spy, s.order, s.turn = {}, None, [], 0
        s.clues, s.chat, s.votes, s.cands, s.revoted, s.ready, s.result = [], [], {}, [], False, set(), None
    def get(s, pid): return next((p for p in s.players if p.id == pid), None)
    def online(s): return [p for p in s.players if p.sock]

def timer(room, secs, fn):
    room.gen += 1; g = room.gen; room.deadline = time.time() + secs
    def run():
        with LOCK:
            if room.gen == g and room.code in ROOMS: fn(room); broadcast(room)
    t = threading.Timer(secs, run); t.daemon = True; t.start()

def sysmsg(room, key, name=""): room.chat.append({"sys": key, "name": name})

def state(r, p):
    return {"t": "state", "code": r.code, "phase": r.phase, "host": r.host, "me": p.id,
        "players": [{"id": q.id, "name": q.name, "score": q.score, "on": q.sock is not None, "av": q.av} for q in r.players],
        "turn": r.order[r.turn] if r.phase == "clue" and r.turn < len(r.order) else None,
        "clues": r.clues, "chat": r.chat[-100:], "left": max(0, int(r.deadline - time.time())) if r.deadline else 0,
        "word": r.words.get(p.id), "cands": r.cands, "voted": list(r.votes), "myvote": r.votes.get(p.id),
        "ready": p.id in r.ready, "revote": r.revoted, "result": r.result, "min": 3}

def broadcast(room):
    for p in list(room.players): p.send(state(room, p))   # private per-player view: only own word included

# ---- game logic (called with LOCK held) ----
def start_round(room):
    on = room.online()
    keep = {p.id for p in on}
    room.players = [p for p in room.players if p.id in keep]
    chat = room.chat; room.reset(); room.chat = chat
    a, b = random.choice(WORDS[room.lang]); random.shuffle(on)
    room.spy = random.choice(on).id
    room.words = {p.id: (b if p.id == room.spy else a) for p in on}
    room.civ, room.spyw = a, b
    room.order = [p.id for p in on]; room.phase = "roles"
    room.chat = []
    timer(room, T_ROLES, begin_clues)

def begin_clues(room):
    room.phase, room.turn = "clue", 0; begin_turn(room)

def begin_turn(room):
    while room.turn < len(room.order) and not (room.get(room.order[room.turn]) and room.get(room.order[room.turn]).sock):
        room.turn += 1
    if room.turn >= len(room.order):
        room.phase = "discussion"; timer(room, T_DISC, begin_vote); return
    timer(room, T_CLUE, next_turn)

def next_turn(room): room.turn += 1; begin_turn(room)

def begin_vote(room, cands=None):
    room.phase, room.votes = "voting", {}
    room.cands = cands or [p.id for p in room.online()]
    timer(room, T_VOTE, tally)

def tally(room):
    counts = {}
    for t in room.votes.values(): counts[t] = counts.get(t, 0) + 1
    top = [k for k, v in counts.items() if v == max(counts.values())] if counts else []
    if len(top) > 1 and not room.revoted:
        room.revoted = True; sysmsg(room, "revote"); begin_vote(room, top); return
    accused = top[0] if len(top) == 1 else None
    spy_won = accused != room.spy
    for p in room.players:
        if p.id == room.spy and spy_won: p.score += 3
        elif p.id != room.spy and not spy_won and p.id in room.words: p.score += 2
    room.result = {"spy": room.spy, "civ": room.civ, "spyw": room.spyw, "accused": accused,
                   "tally": counts, "ballots": dict(room.votes), "spy_won": spy_won}
    room.phase, room.deadline, room.gen = "results", 0, room.gen + 1

def leave(p):
    with LOCK:
        r = p.room; p.sock = None
        if not r or r.code not in ROOMS: return
        if r.phase in ("waiting", "results") or p.left:
            r.players.remove(p); SESS.pop(p.token, None)
            r.cands = [c for c in r.cands if c != p.id]
            if r.host == p.id and r.players: r.host = r.players[0].id
        sysmsg(r, "left", p.name)
        if not r.online():
            ROOMS.pop(r.code, None); r.gen += 1
            for q in r.players: SESS.pop(q.token, None)
            return
        if r.host == p.id or not r.get(r.host) or not r.get(r.host).sock:
            r.host = r.online()[0].id
        if r.phase not in ("waiting", "results") and len(r.online()) < 3:
            sysmsg(r, "aborted"); r.reset(); r.gen += 1
        elif r.phase == "clue" and r.order[r.turn:r.turn + 1] == [p.id]: begin_turn(r)
        elif r.phase == "voting" and all(q.id in r.votes for q in r.online()): tally(r)
        elif r.phase == "roles" and all(q.id in r.ready for q in r.online()): begin_clues(r)
        broadcast(r)

def handle(p, m, sock):
    t = m.get("t")
    def err(k): p.send({"t": "error", "key": k})
    with LOCK:
        if t == "leave":
            if p.room:
                p.left = True; p.send({"t": "left"}); leave(p)
                p.left = False; p.sock = sock; p.room = None; p.token = os.urandom(12).hex()
            return
        if t == "end":
            r = p.room
            if r and r.host == p.id:
                for q in list(r.players):
                    q.send({"t": "left"}); SESS.pop(q.token, None); q.room = None
                ROOMS.pop(r.code, None); r.gen += 1
            return
        if t == "create" or t == "join":
            name = str(m.get("name", "")).strip()[:16]
            if not name: return err("noname")
            if p.room: return
            if t == "create":
                code = "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
                while code in ROOMS: code = "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
                r = ROOMS[code] = Room(code, "ar" if m.get("lang") == "ar" else "en")
            else:
                r = ROOMS.get(str(m.get("code", "")).strip().upper())
                if not r: return err("noroom")
                if r.phase not in ("waiting", "results"): return err("active")
                if len(r.players) >= 10: return err("full")
                if any(q.name.lower() == name.lower() for q in r.players): return err("taken")
            p.name, p.room, p.av = name, r, len(r.players) % 10
            r.players.append(p); SESS[p.token] = p
            if t == "create": r.host = p.id
            p.send({"t": "token", "token": p.token}); sysmsg(r, "joined", name); broadcast(r); return
        if t == "reconnect":
            o = SESS.get(m.get("token"))
            if not o or o.sock or o.room.code not in ROOMS: return err("badtoken")
            o.sock = sock; p.dead_alias = o; o.send({"t": "token", "token": o.token})
            sysmsg(o.room, "back", o.name); broadcast(o.room); return o
        r = p.room
        if not r: return
        if t == "chat":
            txt = str(m.get("text", "")).strip()[:200]
            if txt: r.chat.append({"id": p.id, "name": p.name, "text": txt})
        elif t == "start" and r.host == p.id and r.phase in ("waiting", "results"):
            if len(r.online()) < 3: return err("min")
            start_round(r)
        elif t == "ready" and r.phase == "roles":
            r.ready.add(p.id)
            if all(q.id in r.ready for q in r.online()): begin_clues(r)
        elif t == "clue" and r.phase == "clue" and r.turn < len(r.order) and r.order[r.turn] == p.id:
            txt = str(m.get("text", "")).strip()[:40]
            if not txt: return
            if r.words[p.id].lower() in txt.lower(): return err("secret")
            r.clues.append({"id": p.id, "name": p.name, "text": txt}); next_turn(r)
        elif t == "vote" and r.phase == "voting" and p.id not in r.votes:
            tg = m.get("target")
            if tg == p.id or tg not in r.cands: return err("badvote")
            r.votes[p.id] = tg
            if all(q.id in r.votes for q in r.online()): tally(r)
        else: return
        broadcast(r)

# ---- WebSocket / HTTP layer ----
def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        c = sock.recv(n - len(buf))
        if not c: raise ConnectionError
        buf += c
    return buf

def read_frame(sock):
    b1, b2 = recv_exact(sock, 2); op = b1 & 15; n = b2 & 127
    if n == 126: n = struct.unpack(">H", recv_exact(sock, 2))[0]
    elif n == 127: n = struct.unpack(">Q", recv_exact(sock, 8))[0]
    if n > 8192: raise ConnectionError
    mask = recv_exact(sock, 4) if b2 & 128 else b"\0\0\0\0"
    data = bytes(b ^ mask[i % 4] for i, b in enumerate(recv_exact(sock, n)))
    return op, data

def client(sock, addr):
    p = None
    try:
        req = b""
        while b"\r\n\r\n" not in req and len(req) < 8192:
            c = sock.recv(2048)
            if not c: return
            req += c
        head = req.decode("latin1").split("\r\n"); hd = {}
        for l in head[1:]:
            if ":" in l: k, v = l.split(":", 1); hd[k.strip().lower()] = v.strip()
        if hd.get("upgrade", "").lower() != "websocket":
            body = open(os.path.join(HERE, "static", "index.html"), "rb").read()
            sock.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)
            return
        acc = base64.b64encode(hashlib.sha1(hd["sec-websocket-key"].encode() + GUID).digest())
        sock.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        p = Player("", sock)
        while True:
            op, data = read_frame(sock)
            if op == 8: break
            if op == 9:
                with p.slock: sock.sendall(b"\x8a" + bytes([len(data)]) + data)
            elif op == 1:
                try: m = json.loads(data.decode())
                except ValueError: continue
                if isinstance(m, dict):
                    o = handle(p, m, sock)
                    if o: p = o
    except (OSError, ConnectionError, KeyError, UnicodeDecodeError):
        pass
    except Exception as e: print("error:", e)
    finally:
        if p and p.room: leave(p)
        try: sock.close()
        except OSError: pass

def main(port):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port)); srv.listen(50)
    ip = "localhost"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8", 80)); ip = s.getsockname()[0]
    except OSError: pass
    print(f"Who Is the Spy? running. Open http://{ip}:{port} (LAN) or http://localhost:{port}")
    while True:
        c, a = srv.accept(); threading.Thread(target=client, args=(c, a), daemon=True).start()

if __name__ == "__main__": main(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
