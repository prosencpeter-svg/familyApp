import json
import os
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

try:
    from pywebpush import webpush, WebPushException
except Exception:
    webpush = None
    WebPushException = Exception

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE_DIR, "state.json")
KEYS_FILE = os.path.join(BASE_DIR, "vapid_keys.json")
LOCK = threading.Lock()

DEFAULT_STATE = {
    "messages": [],
    "private_messages": {},
    "events": [],
    "shop": [],
    "photos": [],
    "members": [],
    "calls": [],
    "push_subscriptions": []
}

def load_keys():
    env_pub = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    env_priv = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    if env_pub and env_priv:
        return {
            "publicKey": env_pub,
            "privateKey": env_priv,
            "subject": os.environ.get("VAPID_SUBJECT", "mailto:druzina@example.com")
        }
    if os.path.exists(KEYS_FILE):
        with open(KEYS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"publicKey": "", "privateKey": "", "subject": "mailto:druzina@example.com"}

VAPID = load_keys()

def load_state():
    if not os.path.exists(STATE_FILE):
        save_state(DEFAULT_STATE)
        return json.loads(json.dumps(DEFAULT_STATE))
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    for k, v in DEFAULT_STATE.items():
        if k not in data:
            data[k] = json.loads(json.dumps(v))
    return data

def save_state(data):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)

def dm_key(p1, p2):
    pair = sorted([str(p1).strip(), str(p2).strip()])
    return f"{pair[0]}__{pair[1]}"

def send_push_to_all(title, body, exclude_phone=None, only_phone=None):
    if not webpush or not VAPID.get("publicKey") or not VAPID.get("privateKey"):
        return
    with LOCK:
        subs = list(STATE.get("push_subscriptions", []))
    stale_endpoints = []
    payload = json.dumps({"title": title, "body": body, "url": "/"}, ensure_ascii=False)
    for s in subs:
        phone = s.get("phone")
        endpoint = (s.get("subscription") or {}).get("endpoint")
        if not endpoint:
            continue
        if only_phone and phone != only_phone:
            continue
        if not only_phone and exclude_phone and phone == exclude_phone:
            continue
        try:
            webpush(
                subscription_info=s["subscription"],
                data=payload,
                vapid_private_key=VAPID["privateKey"],
                vapid_claims={"sub": VAPID.get("subject", "mailto:druzina@example.com")},
                timeout=8
            )
        except WebPushException as ex:
            resp = getattr(ex, "response", None)
            if resp is not None and getattr(resp, "status_code", None) in (404, 410):
                stale_endpoints.append(endpoint)
        except Exception:
            pass
    if stale_endpoints:
        with LOCK:
            STATE["push_subscriptions"] = [
                x for x in STATE.get("push_subscriptions", [])
                if (x.get("subscription") or {}).get("endpoint") not in stale_endpoints
            ]
            save_state(STATE)

STATE = load_state()

class FamilyHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            with LOCK:
                self._send_json(STATE)
            return
        if parsed.path == "/api/vapid-public-key":
            self._send_json({"publicKey": VAPID.get("publicKey", "")})
            return
        super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            data = self._read_json()
        except Exception:
            self._send_json({"error": "Neveljaven JSON"}, status=400)
            return

        push_job = None
        with LOCK:
            if path == "/api/subscribe-push":
                sub = data.get("subscription")
                phone = str(data.get("phone", "")).strip()
                name = str(data.get("name", "")).strip()
                endpoint = (sub or {}).get("endpoint")
                if endpoint:
                    STATE["push_subscriptions"] = [
                        x for x in STATE.get("push_subscriptions", [])
                        if (x.get("subscription") or {}).get("endpoint") != endpoint
                    ]
                    STATE["push_subscriptions"].append({
                        "phone": phone,
                        "name": name,
                        "subscription": sub
                    })
                    save_state(STATE)
                self._send_json({"ok": True})
                return

            if path == "/api/register":
                name = str(data.get("name", "")).strip()
                phone = str(data.get("phone", "")).strip()
                if not name or not phone:
                    self._send_json({"error": "Manjka ime ali telefon"}, status=400)
                    return
                existing = next((m for m in STATE["members"] if m.get("phone") == phone), None)
                if existing:
                    existing["name"] = name
                    existing["online"] = True
                else:
                    STATE["members"].append({
                        "id": int(data.get("id") or (len(STATE["members"]) + 1)),
                        "name": name,
                        "phone": phone,
                        "online": True
                    })
                save_state(STATE)
                self._send_json(STATE)
                return

            if path == "/api/member-status":
                mid = data.get("id")
                online = bool(data.get("online", True))
                for m in STATE["members"]:
                    if m.get("id") == mid:
                        m["online"] = online
                        break
                save_state(STATE)
                self._send_json(STATE)
                return

            if path == "/api/message":
                STATE["messages"].append(data)
                save_state(STATE)
                is_sos = bool(data.get("isSos"))
                sender_name = data.get("name", "Družina")
                sender_phone = data.get("phone", "")
                msg_text = data.get("text", "")
                push_job = (
                    f"SOS • {sender_name}" if is_sos else f"Sporočilo • {sender_name}",
                    f"Nujni SOS klic/opozorilo ({sender_phone})" if is_sos else msg_text,
                    sender_phone,
                    None
                )
                self._send_json(STATE)

            elif path == "/api/private-message":
                sender_phone = str(data.get("fromPhone", "")).strip()
                target_phone = str(data.get("toPhone", "")).strip()
                if sender_phone and target_phone:
                    key = dm_key(sender_phone, target_phone)
                    bucket = STATE["private_messages"].setdefault(key, [])
                    bucket.append(data)
                    save_state(STATE)
                    push_job = (
                        f"Zasebno sporočilo • {data.get('fromName', 'Član')}",
                        data.get("text", ""),
                        sender_phone,
                        target_phone
                    )
                self._send_json(STATE)

            elif path == "/api/call":
                action = data.get("action", "start")
                cid = data.get("id")
                if action == "start":
                    for old in STATE["calls"]:
                        if old.get("fromPhone") == data.get("fromPhone") or old.get("toPhone") == data.get("toPhone"):
                            old["status"] = "ended"
                            old["active"] = False
                    call_obj = {
                        "id": cid,
                        "status": "ringing",
                        "active": True,
                        "withVideo": bool(data.get("withVideo")),
                        "fromName": data.get("fromName", ""),
                        "fromPhone": data.get("fromPhone", ""),
                        "toName": data.get("toName", ""),
                        "toPhone": data.get("toPhone", ""),
                        "offer": data.get("offer"),
                        "answer": None,
                        "callerIce": [],
                        "calleeIce": []
                    }
                    STATE["calls"].append(call_obj)
                    STATE["calls"] = STATE["calls"][-20:]
                    save_state(STATE)
                    push_job = (
                        "Dohodni video klic" if call_obj["withVideo"] else "Dohodni klic",
                        f"{call_obj['fromName']} ({call_obj['fromPhone']}) kliče tebe",
                        call_obj["fromPhone"],
                        call_obj["toPhone"]
                    )
                elif action == "answer":
                    for c in STATE["calls"]:
                        if c.get("id") == cid:
                            c["status"] = "connected"
                            c["answer"] = data.get("answer")
                            break
                    save_state(STATE)
                elif action == "ice":
                    side = data.get("side")
                    cand = data.get("candidate")
                    for c in STATE["calls"]:
                        if c.get("id") == cid and cand:
                            key = "callerIce" if side == "caller" else "calleeIce"
                            c.setdefault(key, []).append(cand)
                            break
                    save_state(STATE)
                elif action in ("end", "reject"):
                    for c in STATE["calls"]:
                        if c.get("id") == cid:
                            c["status"] = "rejected" if action == "reject" else "ended"
                            c["active"] = False
                            break
                    save_state(STATE)
                self._send_json(STATE)

            elif path == "/api/react":
                msg_id = data.get("id")
                emoji = data.get("emoji", "👍")
                for m in STATE["messages"]:
                    if m.get("id") == msg_id:
                        reactions = m.setdefault("reactions", {})
                        reactions[emoji] = int(reactions.get(emoji, 0)) + 1
                        break
                save_state(STATE)
                self._send_json(STATE)

            elif path == "/api/event":
                STATE["events"].insert(0, data)
                save_state(STATE)
                self._send_json(STATE)

            elif path == "/api/shop":
                if data.get("action") == "toggle":
                    sid = data.get("id")
                    for item in STATE["shop"]:
                        if item.get("id") == sid:
                            item["done"] = not bool(item.get("done"))
                            break
                else:
                    STATE["shop"].insert(0, data)
                save_state(STATE)
                self._send_json(STATE)

            elif path == "/api/photo":
                if data.get("action") == "like":
                    pid = data.get("id")
                    for p in STATE["photos"]:
                        if p.get("id") == pid:
                            p["likes"] = int(p.get("likes", 0)) + 1
                            break
                else:
                    STATE["photos"].insert(0, data)
                save_state(STATE)
                self._send_json(STATE)

            else:
                self._send_json({"error": "Neznana pot"}, status=404)
                return

        if push_job:
            t_title, t_body, ex_phone, only_p = push_job
            threading.Thread(
                target=send_push_to_all,
                args=(t_title, t_body, ex_phone, only_p),
                daemon=True
            ).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8105))
    server = ThreadingHTTPServer(("0.0.0.0", port), FamilyHandler)
    print(f"Strežnik teče na vratih {port}")
    server.serve_forever()
