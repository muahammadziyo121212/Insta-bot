import os, io, time, base64, threading, logging
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import requests
from PIL import Image

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bot")

E = os.environ
TG = f"https://api.telegram.org/bot{E['TELEGRAM_TOKEN']}"
ADMIN = int(E.get("ADMIN_CHAT_ID") or "0")
ADMIN_USER = (E.get("ADMIN_USERNAME") or "isamuv").lstrip("@").lower()
PROMPT = E.get("SYSTEM_PROMPT", "Sen Instagram sahifa yordamchisisan. Qisqa, xushmuomala javob ber. "
               "Foydalanuvchi qaysi tilda yozsa, shu tilda javob ber. Bilmagan narsangni o'ylab topma.")
INTERVAL = int(E.get("POLL_SECONDS", "60"))
CATBOX = "https://catbox.moe/user/api.php"

state = {"dm": True, "comments": False, "dm_count": 0, "comment_count": 0}
START = time.time()
done = set()
pending = {}
wait_reel = None
me_box = {"me": None}
composio = None


def client():
    global composio
    if composio is None:
        if not E.get("COMPOSIO_API_KEY") or not E.get("COMPOSIO_USER_ID"):
            raise RuntimeError("COMPOSIO_API_KEY va COMPOSIO_USER_ID kerak")
        from composio import Composio
        composio = Composio(api_key=E["COMPOSIO_API_KEY"], toolkit_versions={"instagram": "latest"})
    return composio


def ig(slug, **args):
    r = client().tools.execute(slug, user_id=E["COMPOSIO_USER_ID"], arguments=args,
                               dangerously_skip_version_check=True)
    if not r.get("successful"):
        raise RuntimeError(f"{slug}: {r.get('error')}")
    return r.get("data") or {}


def pick_id(d):
    if isinstance(d, dict):
        if d.get("id"):
            return str(d["id"])
        for key in ("data", "response"):
            found = pick_id(d.get(key))
            if found:
                return found
    return ""


def rows(d):
    while isinstance(d, dict):
        d = d.get("data", [])
    return d or []


def ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z").astimezone(timezone.utc).timestamp()


def ai_ready():
    return all(E.get(k) for k in ("AI_BASE_URL", "AI_API_KEY", "AI_MODEL"))


def ai(history):
    r = requests.post(
        E["AI_BASE_URL"].rstrip("/") + "/chat/completions",
        headers={"Authorization": f"Bearer {E['AI_API_KEY']}"},
        json={"model": E["AI_MODEL"],
              "messages": [{"role": "system", "content": PROMPT}] + history},
        timeout=60)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()[:900]


def caption_for(topic, kind):
    topic = (topic or "").strip()
    if not ai_ready():
        return topic or ("Reel" if kind == "reel" else "Post")
    ask = ("Instagram reel uchun qisqa matn va 3 ta heshteg yoz. Faqat matnning o'zini ber. Mavzu: "
           if kind == "reel" else
           "Instagram post uchun qisqa matn va 3 ta heshteg yoz. Faqat matnning o'zini ber. Mavzu: ")
    try:
        return ai([{"role": "user", "content": ask + (topic or "oddiy chiroyli post")}])
    except Exception as e:
        log.warning("Matn xato: %s", e)
        return topic or ("Reel" if kind == "reel" else "Post")


def catbox_upload(data, filename):
    form = {"reqtype": "fileupload"}
    if E.get("CATBOX_USERHASH"):
        form["userhash"] = E["CATBOX_USERHASH"]
    r = requests.post(CATBOX, data=form, files={"fileToUpload": (filename, data)}, timeout=300)
    r.raise_for_status()
    url = r.text.strip()
    if not url.startswith("http"):
        raise RuntimeError(f"Catbox: {url[:300]}")
    return url


def make_image(topic):
    if not E.get("AI_IMAGE_MODEL"):
        raise RuntimeError("AI_IMAGE_MODEL kerak")
    r = requests.post(
        E["AI_BASE_URL"].rstrip("/") + "/images/generations",
        headers={"Authorization": f"Bearer {E['AI_API_KEY']}"},
        json={"model": E["AI_IMAGE_MODEL"], "prompt": topic, "n": 1,
              **({"response_format": "b64_json"} if "googleapis" in E.get("AI_BASE_URL", "") else {})},
        timeout=180)
    r.raise_for_status()
    d = r.json()["data"][0]
    raw = base64.b64decode(d["b64_json"]) if d.get("b64_json") else requests.get(d["url"], timeout=60).content
    out = io.BytesIO()
    Image.open(io.BytesIO(raw)).convert("RGB").save(out, "JPEG", quality=92)
    return out.getvalue()


def check_dms(me):
    for c in rows(ig("INSTAGRAM_LIST_ALL_CONVERSATIONS", limit=20)):
        try:
            msgs = rows(ig("INSTAGRAM_LIST_ALL_MESSAGES", conversation_id=c["id"], limit=10))
            msgs.sort(key=lambda m: ts(m["created_time"]))
            if not msgs:
                continue
            last = msgs[-1]
            sender = last.get("from", {})
            if (sender.get("username") == me["username"] or last["id"] in done
                    or not last.get("message") or time.time() - ts(last["created_time"]) > 23 * 3600):
                continue
            history = [{"role": "assistant" if m.get("from", {}).get("username") == me["username"] else "user",
                        "content": m["message"]} for m in msgs if m.get("message")]
            ig("INSTAGRAM_SEND_TEXT_MESSAGE", recipient_id=sender["id"], text=ai(history))
            done.add(last["id"])
            state["dm_count"] += 1
        except Exception as e:
            log.warning("DM xato: %s", e)


def check_comments(me):
    for p in rows(ig("INSTAGRAM_GET_IG_USER_MEDIA", ig_user_id="me", limit=5)):
        for c in rows(ig("INSTAGRAM_GET_IG_MEDIA_COMMENTS", ig_media_id=p["id"], limit=25)):
            try:
                if (c["id"] in done or c.get("username") == me["username"]
                        or c.get("parent_id") or ts(c["timestamp"]) < START):
                    continue
                reply = ai([{"role": "user", "content": "Postga izoh: " + c.get("text", "")}])
                ig("INSTAGRAM_POST_IG_COMMENT_REPLIES", ig_comment_id=c["id"], message=reply[:300])
                done.add(c["id"])
                state["comment_count"] += 1
            except Exception as e:
                log.warning("Izoh xato: %s", e)


def publish_image(me, url, caption):
    uid = str(me.get("user_id") or me["id"])
    box = ig("INSTAGRAM_POST_IG_USER_MEDIA", ig_user_id=uid, image_url=url, caption=caption)
    ig("INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH", ig_user_id=uid, creation_id=pick_id(box), max_wait_seconds=90)


def publish_reel(me, url, caption):
    uid = str(me.get("user_id") or me["id"])
    box = ig("INSTAGRAM_POST_IG_USER_MEDIA", ig_user_id=uid, media_type="REELS",
             video_url=url, caption=caption, share_to_feed=True)
    cid = pick_id(box)
    if not cid:
        raise RuntimeError(f"Reel konteyner ID yo'q: {str(box)[:300]}")
    ig("INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH", ig_user_id=uid, creation_id=cid,
       max_wait_seconds=300, poll_interval_seconds=5)


def say(chat, text):
    requests.post(f"{TG}/sendMessage", json={"chat_id": chat, "text": text[:4000]}, timeout=30)


def is_admin(message):
    chat = message["chat"]["id"]
    username = ((message.get("from") or {}).get("username") or "").lower()
    return (ADMIN and chat == ADMIN) or username == ADMIN_USER


HELP = ("/status - holat\n/dm on|off - DM avto javob\n/izoh on|off - izohlarga javob\n"
        "/stat - profil statistikasi\n/post <mavzu> - rasm va matn\n"
        "/reel [matn] - keyin video yuboring\n"
        "Video yuborish ham Reel tayyorlaydi (Catbox URL)\n/ha - joylash\n/yoq - bekor")


def ensure_me():
    if me_box["me"] is None:
        me_box["me"] = ig("INSTAGRAM_GET_USER_INFO", ig_user_id="me")
        log.info("Ulandi: @%s", me_box["me"].get("username"))
    return me_box["me"]


def stage(chat, kind, url, caption, preview=None):
    pending.clear()
    pending.update(kind=kind, url=url, caption=caption)
    if preview:
        requests.post(f"{TG}/sendPhoto", data={"chat_id": chat},
                      files={"photo": ("post.jpg", preview)}, timeout=60)
    say(chat, f"{caption}\n\n{url}\n\nJoylaymi? /ha yoki /yoq")


def receive_video(chat, message):
    global wait_reel
    video = message.get("video") or message.get("video_note")
    doc = message.get("document") or {}
    if video:
        file_id = video["file_id"]
        filename = video.get("file_name") or "reel.mp4"
        size = video.get("file_size") or 0
    elif str(doc.get("mime_type") or "").startswith("video/"):
        file_id = doc["file_id"]
        filename = doc.get("file_name") or "reel.mp4"
        size = doc.get("file_size") or 0
    else:
        return say(chat, "Video yuboring (MP4).")
    if size > 20 * 1024 * 1024:
        return say(chat, "Video 20 MB dan katta. Telegram bot shundan kattasini yuklay olmaydi.")
    say(chat, "Video Catbox ga yuklanmoqda...")
    meta = requests.get(f"{TG}/getFile", params={"file_id": file_id}, timeout=60).json()
    if not meta.get("ok"):
        raise RuntimeError(meta.get("description") or "getFile xato")
    path = meta["result"]["file_path"]
    blob = requests.get(f"https://api.telegram.org/file/bot{E['TELEGRAM_TOKEN']}/{path}", timeout=180)
    blob.raise_for_status()
    url = catbox_upload(blob.content, filename if "." in filename else "reel.mp4")
    hint = (message.get("caption") or "").strip()
    if wait_reel and not hint:
        hint = wait_reel
    wait_reel = None
    caption = caption_for(hint, "reel")
    stage(chat, "reel", url, caption)


def command(chat, text):
    global wait_reel
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@", 1)[0]
    if cmd in ("/dm", "/izoh") and arg in ("on", "off"):
        state["dm" if cmd == "/dm" else "comments"] = arg == "on"
        say(chat, "Saqlandi")
    elif cmd == "/status":
        say(chat, f"DM: {'on' if state['dm'] else 'off'} ({state['dm_count']} javob)\n"
                  f"Izoh: {'on' if state['comments'] else 'off'} ({state['comment_count']} javob)\n"
                  f"Admin: @{ADMIN_USER}")
    elif cmd == "/stat":
        u = ig("INSTAGRAM_GET_USER_INFO", ig_user_id="me")
        me_box["me"] = u
        say(chat, f"@{u.get('username')}\nObunachilar: {u.get('followers_count')}\n"
                  f"Postlar: {u.get('media_count')}")
    elif cmd == "/post" and arg:
        say(chat, "Rasm yaratilmoqda...")
        jpg = make_image(arg)
        url = catbox_upload(jpg, "post.jpg")
        stage(chat, "image", url, caption_for(arg, "image"), jpg)
    elif cmd == "/reel":
        wait_reel = arg.strip()
        say(chat, "Endi video yuboring. MP4, 20 MB gacha."
                  + (f"\nMatn: {wait_reel}" if wait_reel else ""))
    elif cmd == "/ha" and pending:
        me = ensure_me()
        say(chat, "Joylanmoqda, video bo'lsa 1-3 daqiqa kuting...")
        if pending.get("kind") == "reel":
            publish_reel(me, pending["url"], pending["caption"])
            pending.clear()
            say(chat, "Reel joylandi")
        else:
            publish_image(me, pending["url"], pending["caption"])
            pending.clear()
            say(chat, "Post joylandi")
    elif cmd == "/yoq":
        pending.clear()
        wait_reel = None
        say(chat, "Bekor qilindi")
    else:
        say(chat, HELP)


def handle(message):
    chat = message["chat"]["id"]
    if not is_admin(message):
        return say(chat, f"Ruxsat yo'q. Sizning chat ID: {chat}")
    if message.get("text"):
        return command(chat, message["text"])
    if message.get("video") or message.get("video_note") or str((message.get("document") or {}).get("mime_type") or "").startswith("video/"):
        return receive_video(chat, message)
    say(chat, HELP)


def telegram_loop():
    offset = 0
    while True:
        try:
            r = requests.get(f"{TG}/getUpdates",
                             params={"offset": offset, "timeout": 30, "allowed_updates": ["message"]},
                             timeout=40).json()
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                m = u.get("message") or {}
                if not m:
                    continue
                try:
                    handle(m)
                except Exception as e:
                    log.warning("Buyruq xato: %s", e)
                    say(m["chat"]["id"], f"Xato: {e}"[:1000])
            if not r.get("ok"):
                time.sleep(5)
        except Exception as e:
            log.warning("Telegram xato: %s", type(e).__name__)
            time.sleep(5)


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"ok")
    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *a):
        pass


def main():
    server = ThreadingHTTPServer(("0.0.0.0", int(E.get("PORT", "10000"))), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=telegram_loop, daemon=True).start()
    while True:
        try:
            me = ensure_me()
        except Exception as e:
            log.warning("Instagram ulanmadi: %s", e)
            time.sleep(30)
            continue
        for key, job in (("dm", check_dms), ("comments", check_comments)):
            if state[key]:
                try:
                    job(me)
                except Exception as e:
                    log.warning("%s xato: %s", key, e)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
