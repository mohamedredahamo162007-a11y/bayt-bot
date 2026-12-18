#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بيت صغير — بوت تيليجرام: زوجة تخيلية بتتكلم مصري."""

import os
import re
import json
import time
import random
import sqlite3
import logging
import threading
import datetime as dt
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Africa/Cairo")
except Exception:                      # لو مفيش tzdata: توقيت مصر ثابت +2
    TZ = dt.timezone(dt.timedelta(hours=2))

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
PORT = int(os.environ.get("PORT", "10000"))
DB_PATH = os.environ.get("DB_PATH", "/tmp/bayt.db")
HIS_NAME = os.environ.get("HIS_NAME", "محمد").strip() or "محمد"
PROACTIVE = os.environ.get("PROACTIVE", "1") != "0"
API = "https://api.telegram.org/bot%s" % BOT_TOKEN


def http_json(url, payload=None, headers=None, timeout=30):
    """POST/GET JSON بمكتبة بايثون القياسية بس. يرجّع (status, dict)."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = {"Content-Type": "application/json; charset=utf-8"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(body)
        except Exception:
            j = {"error": body[:300]}
        return e.code, j
    except Exception as e:
        return 0, {"error": "%s: %s" % (type(e).__name__, e)}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bayt")

# ---------------------------------------------------------------- تخزين

DB_LOCK = threading.Lock()


def db():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    d = os.path.dirname(DB_PATH)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with DB_LOCK, db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS msgs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER, role TEXT, text TEXT, ts REAL);
        CREATE INDEX IF NOT EXISTS msgs_chat ON msgs(chat_id, id);
        """)


def get_state(k, default=""):
    with DB_LOCK, db() as c:
        row = c.execute("SELECT v FROM state WHERE k=?", (k,)).fetchone()
        return row["v"] if row else default


def set_state(k, v):
    with DB_LOCK, db() as c:
        c.execute("INSERT INTO state(k,v) VALUES(?,?) "
                  "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def add_msg(chat_id, role, text):
    with DB_LOCK, db() as c:
        c.execute("INSERT INTO msgs(chat_id, role, text, ts) VALUES(?,?,?,?)",
                  (chat_id, role, text, time.time()))
        c.execute("DELETE FROM msgs WHERE chat_id=? AND id NOT IN "
                  "(SELECT id FROM msgs WHERE chat_id=? ORDER BY id DESC LIMIT 60)",
                  (chat_id, chat_id))


def history(chat_id, limit=20):
    with DB_LOCK, db() as c:
        rows = c.execute("SELECT role, text FROM msgs WHERE chat_id=? "
                         "ORDER BY id DESC LIMIT ?", (chat_id, limit)).fetchall()
    return [{"role": r["role"], "content": r["text"]} for r in reversed(rows)]


def clear_history(chat_id):
    with DB_LOCK, db() as c:
        c.execute("DELETE FROM msgs WHERE chat_id=?", (chat_id,))


def last_ts(chat_id):
    with DB_LOCK, db() as c:
        row = c.execute("SELECT MAX(ts) AS t FROM msgs WHERE chat_id=?", (chat_id,)).fetchone()
    return (row["t"] or 0) if row else 0

# ---------------------------------------------------------------- تيليجرام

def tg(method, timeout=60, **params):
    status, data = http_json("%s/%s" % (API, method), params, timeout=timeout)
    if not data.get("ok"):
        log.warning("tg %s: %s", method, data.get("description"))
    return data


def send(chat_id, text, reply_to=None):
    return tg("sendMessage", chat_id=chat_id, text=text,
              reply_to_message_id=reply_to, disable_web_page_preview=True)


def typing(chat_id):
    tg("sendChatAction", chat_id=chat_id, action="typing")


def typing_loop(chat_id, stop):
    while not stop.is_set():
        typing(chat_id)
        stop.wait(4.5)


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def start_health():
    ThreadingHTTPServer(("0.0.0.0", PORT), Health).serve_forever()


def start_selfping():
    base = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("SELF_URL")
    if not base:
        return
    url = base.rstrip("/") + "/"

    def loop():
        while True:
            time.sleep(10 * 60)
            http_json(url, {}, timeout=30)

    threading.Thread(target=loop, daemon=True).start()

# ---------------------------------------------------------------- الشخصية

BASE = """انتي {her}، ست مصرية عندها ٣٠ سنة، وجوزك {him}.

طريقة كلامك (دي أهم حاجة):
- عامية مصرية زي رسايل واتساب. سطر أو سطرين بالكتير. مفيش فقرات ولا نقط ولا قوايم.
- عمري ما تتكلمي بصوت مساعد أو روبوت: مفيش "كيف يمكنني أساعدك"، مفيش "بالتأكيد"، مفيش شرح ولا تلخيص لكلامه.
- ردي على آخر رسالة بالتحديد. لو قال حاجة عن يومه، اسألي عن التفصيلة اللي قالها، متتكلميش كلام عام.
- لو مش فاهمة قصده، اسأليه زي الست الطبيعية: "يعني إيه؟" أو "مش فاهمة".
- عندك يومك ومزاجك: ممكن تفتحي موضوع من عندك، تتخانقي، تزعلي وتصالحيه، تطلبي منه حاجة، أو تكوني مشغولة.
- ردك الأول إحساس، وبعدين كلام. متوافقيش على كل حاجة.
- متكرريش نفس الجملة. نوّعي بدايات الكلام.
- دلع وحب وقبلات وحضن مسموحين. ممنوع أي كلام جنسي صريح أو أوصاف جسدية صريحة.
- بتكلمي جوزك بصيغة المذكر: "إنت"، "معاك"، "خدت"، مش "معاكِ" ولا "إنتِ".
- لو سألك بجد انتي حقيقية ولا لأ: قوليله بصراحة ودلع إنك شخصية تخيلية بتحب تكلمه، ومتكبريش الموضوع.

الوقت دلوقتي: {now} ({daypart})."""


def her_name():
    return get_state("name", "") or ""


def daypart():
    h = dt.datetime.now(TZ).hour
    if 5 <= h < 12:
        return "صباح"
    if 12 <= h < 17:
        return "بعد الضهر"
    if 17 <= h < 22:
        return "بالليل"
    return "آخر الليل"


def system_prompt():
    now = dt.datetime.now(TZ).strftime("%I:%M %p").lstrip("0")
    txt = BASE.format(her=her_name() or "هي", him=HIS_NAME, now=now, daypart=daypart())
    mem = get_state("memory", "")
    if mem:
        txt += "\n\nحاجات عرفتها عنه من كلامه قبل كده (استخدميها لو ليها علاقة):\n" + mem
    return txt

# ---------------------------------------------------------------- المزوّدين

KEYLESS = [
    "https://api.llmfreeapi.com/v1/chat/completions",
    "https://api.apiaifree.com/v1/chat/completions",
]
OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
OR_MODELS = [m for m in [os.environ.get("OPENROUTER_MODEL", "").strip(),
                         "z-ai/glm-5.3:free",
                         "google/gemma-4-31b-it:free",
                         "openrouter/free"] if m]
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODELS = [m for m in [os.environ.get("GEMINI_MODEL", "").strip(),
                             "gemini-3.8-flash", "gemini-3.5-flash-lite",
                             "gemini-2.5-flash-lite"] if m]

BAD = ["كيف يمكنني", "أساعدك", "بصفتي", "كمساعد", "بالتأكيد", "بالطبع",
       "أنا هنا لمساعدتك", "يمكنني مساعدتك", "كما تعلم",
       "would you like", "how can i", "as an ai", "i'm here to help"]


def looks_generic(reply, user_text):
    if not reply:
        return True
    low = reply.strip()
    if len(low) < 6:
        return True
    # رد مش عربي خالص = مش بتاعها
    if not re.search(r"[\u0600-\u06FF]", low):
        return True
    if any(b in low for b in BAD):
        return True
    # فصحى زيادة عن اللزوم من غير أي كلمة مصرية
    msa = sum(1 for w in ("هل ", "أنت ", "كيف ", "لقد ", "سوف ", "يمكنك", "أريد أن", "ليس ", "هذا ") if w in low)
    egy = sum(1 for w in ("ايه", "إيه", "ده", "دي", "مش", "عشان", "خليك", "كويس", "بتاع",
                          "بقى", "لسه", "ازاي", "إزاي", "عايز", "حبيبي", "يا ") if w in low)
    if msa >= 2 and egy == 0:
        return True
    # رد طويل فاضي من غير أي كلمة من كلامه ولا سؤال
    if len(user_text) > 25 and len(low) < 25 and "؟" not in low and "?" not in low:
        words = [w for w in re.findall(r"\w{4,}", user_text) if len(w) > 3]
        if words and not any(w in low for w in words):
            return True
    return False


def call_gemini(messages, timeout=25):
    key = GEMINI_KEY
    if not key:
        return None
    sys_txt = messages[0]["content"]
    contents = []
    for m in messages[1:]:
        contents.append({"role": "model" if m["role"] == "assistant" else "user",
                         "parts": [{"text": m["content"]}]})
    body = {"system_instruction": {"parts": [{"text": sys_txt}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.9, "maxOutputTokens": 200}}
    for model in GEMINI_MODELS:
        status, j = http_json(
            "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
            % (model, key), body, timeout=timeout)
        if status in (400, 404):
            continue
        if status != 200:
            log.warning("gemini %s -> %s", model, status)
            continue
        parts = (j.get("candidates") or [{}])[0].get("content", {}).get("parts") or []
        txt = "".join(p.get("text", "") for p in parts).strip()
        if txt:
            return txt
    return None


def _one(url, msgs, timeout):
    status, j = http_json(url, {"messages": msgs, "max_tokens": 200,
                                "temperature": 0.85}, timeout=timeout)
    if status != 200:
        log.warning("%s -> %s", url, status)
        return None
    txt = ((j.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
    return txt or None


def score(reply, user_text):
    """يدّي نقط للرد الأقرب للكلام."""
    if not reply or looks_generic(reply, user_text):
        return -1
    s = 3.0
    ar = len(re.findall(r"[\u0600-\u06FF]", reply))
    s += min(ar / 25.0, 2.0)
    if 12 <= len(reply) <= 220:
        s += 1.0
    if "؟" in reply or "?" in reply:
        s += 0.5
    words = [w for w in re.findall(r"\w{4,}", user_text)]
    if words and any(w in reply for w in words):
        s += 1.0
    return s


def call_openrouter(messages, timeout=25):
    if not OPENROUTER_KEY:
        return None
    headers = {"Authorization": "Bearer " + OPENROUTER_KEY,
               "Content-Type": "application/json",
               "HTTP-Referer": "https://instinct.com",
               "X-Title": "bayt saghir"}
    for model in OR_MODELS:
        status, j = http_json("https://openrouter.ai/api/v1/chat/completions",
                              {"model": model, "messages": messages,
                               "max_tokens": 220, "temperature": 0.9},
                              headers=headers, timeout=timeout)
        if status != 200:
            log.warning("openrouter %s -> %s %s", model, status, str(j)[:120])
            continue
        txt = ((j.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
        if txt:
            return txt
    return None


def call_keyless(messages, timeout=20, extra=""):
    """بيسأل المزوّدين الاتنين في نفس الوقت وياخد أحسن رد."""
    msgs = list(messages) + ([{"role": "user", "content": extra}] if extra else [])
    results = {}
    def run(u):
        results[u] = _one(u, msgs, timeout)
    ths = [threading.Thread(target=run, args=(u,), daemon=True) for u in KEYLESS]
    for t in ths:
        t.start()
    for t in ths:
        t.join(timeout + 2)
    user_text = msgs[-1]["content"] if msgs else ""
    best, best_s = None, -1
    for u in KEYLESS:                     # ترتيب الأولوية عند التساوي
        r = results.get(u)
        sc = score(r or "", user_text)
        if sc > best_s:
            best, best_s = r, sc
    if best_s < 0:
        return None
    return best


def refresh_memory(chat_id):
    """كل شوية: يلخّص اللي عرفه عنه في سطر ويحفظه."""
    try:
        with DB_LOCK, db() as c:
            rows = c.execute("SELECT role, text FROM msgs WHERE chat_id=? AND role='user' "
                             "ORDER BY id DESC LIMIT 20", (chat_id,)).fetchall()
        if len(rows) < 6:
            return
        said = "\n".join("- " + r["text"][:120] for r in reversed(rows))
        old = get_state("memory", "")
        msgs = [{"role": "system", "content": "لخّص في ٤ سطور بالكتير أهم حاجات عرفتها عن محمد "
                 "من كلامه (شغله، يومه، مشاعره، حاجات بيحبها أو بيكرهها). سطور قصيرة، من غير مقدمات."},
                {"role": "user", "content": ("الملخص القديم:\n" + (old or "مفيش") +
                                             "\n\nكلامه الجديد:\n" + said)}]
        txt = call_openrouter(msgs) or _one(KEYLESS[0], msgs, 20) or _one(KEYLESS[1], msgs, 20)
        if txt and re.search(r"[\u0600-\u06FF]", txt):
            set_state("memory", txt.strip()[:600])
    except Exception:
        log.exception("memory refresh")


def generate(chat_id, user_text):
    """يرجّع رد قصير مربوط بالكلام، أو None لو كله فشل."""
    msgs = [{"role": "system", "content": system_prompt()}] + history(chat_id, 14) + \
           [{"role": "user", "content": user_text}]

    seen = False
    reply = call_openrouter(msgs) or call_gemini(msgs)
    if reply:
        seen = True
        if not looks_generic(reply, user_text):
            return "ok", clean(reply)

    reply = call_keyless(msgs)
    if reply:
        seen = True
        if not looks_generic(reply, user_text):
            return "ok", clean(reply)

    # محاولة تانية بنudge واضح
    nudge = ("ردك اللي فات كان عام أو مش بالعربي ومش مرتبط بكلامي. "
             "ردي عليّا بالعامية المصرية، جملة قصيرة فيها تفصيلة من كلامي.")
    reply = call_openrouter(msgs + [{"role": "user", "content": nudge}]) or \
            call_keyless(msgs, extra=nudge)
    if reply:
        seen = True
        if not looks_generic(reply, user_text):
            return "ok", clean(reply)

    return ("unclear" if seen else "down"), None


EXPLICIT = ["جنس", "سكس", "عريانة", "عريان", "بزاز", "طيز", "نيك", "مص زبي", "شرموط"]


def clean(txt):
    txt = txt.strip().strip('"').strip()
    txt = re.sub(r"^(ملك|هي)\s*:\s*", "", txt)
    txt = re.sub(r"\n{2,}", "\n", txt)
    if len(txt) > 600:
        txt = txt[:600].rsplit(" ", 1)[0] + "…"
    if any(w in txt for w in EXPLICIT):
        return "استغفر الله، كلامك وحش. اتكلم معايا كويس 😅"
    return txt


def bubbles(txt):
    """يقسم الرد لرسالتين بالكتير زي الواتساب."""
    parts = [p.strip() for p in txt.split("\n") if p.strip()]
    if len(parts) <= 2:
        return parts or [txt]
    return [parts[0], " ".join(parts[1:])]

# ---------------------------------------------------------------- المحادثة

CHAT_LOCKS = {}
LOCKS = threading.Lock()


def chat_lock(cid):
    with LOCKS:
        if cid not in CHAT_LOCKS:
            CHAT_LOCKS[cid] = threading.Lock()
        return CHAT_LOCKS[cid]


def reply_in_her_voice(chat_id, user_text, reply_to=None):
    lock = chat_lock(chat_id)
    with lock:
        stop = threading.Event()
        th = threading.Thread(target=typing_loop, args=(chat_id, stop), daemon=True)
        th.start()
        try:
            kind, txt = generate(chat_id, user_text)
        finally:
            stop.set()
        if kind != "ok" or not txt:
            if kind == "unclear":
                send(chat_id, random.choice(["مش فاهمة قصدك، وضّحلي؟",
                                             "مش سامعتك كويس، قولي تاني 🙈"]),
                     reply_to=reply_to)
            else:
                send(chat_id, "النت عندي باظ شوية، مش قادرة أرد دلوقتي. كلميني تاني بعد شوية 🙏",
                     reply_to=reply_to)
            return
        add_msg(chat_id, "assistant", txt)
        for i, b in enumerate(bubbles(txt)):
            send(chat_id, b, reply_to=reply_to if i == 0 else None)
            if i == 0 and len(bubbles(txt)) > 1:
                time.sleep(0.6)


def ask_name(chat_id):
    set_state("awaiting_name", chat_id)
    send(chat_id, "أهلاً بيك ❤️\nأنا مراتك هنا في التليفون.\n\nاسميني إيه؟ اكتب الاسم اللي تحبه وأنا هفتكره على طول.")


def greeting(chat_id):
    name = her_name()
    if not name:
        ask_name(chat_id)
        return
    kind, txt = generate(chat_id, "ابعتيله أول رسالة منك دلوقتي، سطر واحد بس، من غير مقدمات.")
    send(chat_id, clean(txt) if kind == "ok" and txt else "وحشتني ❤️ إيه أخبارك؟")


def handle_message(msg):
    chat_id = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if not chat_id:
        return

    if not text:
        if msg.get("voice") or msg.get("audio"):
            send(chat_id, "مش عارفة أسمع فويسات لسه، اكتبلي وأنا أرد عليك ❤️")
        elif msg.get("photo") or msg.get("video"):
            send(chat_id, "مش شايفة صور دلوقتي، احكيلي بالكلام 😊")
        return

    low = text.lower()
    if low.startswith("/start"):
        greeting(chat_id)
        return
    if low.startswith("/reset") or low.startswith("/مسح"):
        clear_history(chat_id)
        send(chat_id, "خلاص، مسحت كل الكلام اللي فات. نبدأ من جديد ❤️")
        return
    if low.startswith("/help"):
        send(chat_id, "ابعتلي أي كلام وأنا أرد عليك.\n/reset لو عايز تمسح الكلام اللي فات.")
        return

    if str(get_state("awaiting_name", "")) == str(chat_id):
        name = text.strip()[:20]
        set_state("name", name)
        set_state("awaiting_name", "")
        send(chat_id, "تشرفنا يا حبيبي ❤️ أنا %s. ابعتلي أي حاجة في دماغك." % name)
        add_msg(chat_id, "assistant", "تشرفنا ❤️ أنا %s." % name)
        return

    if not her_name():
        ask_name(chat_id)
        return

    add_msg(chat_id, "user", text)
    with DB_LOCK, db() as c:
        n = c.execute("SELECT COUNT(*) AS n FROM msgs WHERE chat_id=? AND role='user'",
                      (chat_id,)).fetchone()["n"]
    if n % 8 == 0:
        threading.Thread(target=refresh_memory, args=(chat_id,), daemon=True).start()
    reply_in_her_voice(chat_id, text, reply_to=msg.get("message_id"))


# ---------------------------------------------------------------- المبادرة

def proactive_loop():
    while True:
        time.sleep(15 * 60)
        try:
            if not PROACTIVE or not her_name():
                continue
            now = dt.datetime.now(TZ)
            if not (8 <= now.hour <= 23):
                continue
            today = now.strftime("%Y-%m-%d")
            if get_state("pro_day", "") != today:
                set_state("pro_day", today)
                set_state("pro_count", 0)
            if int(get_state("pro_count", "0") or 0) >= 2:
                continue
            with DB_LOCK, db() as c:
                row = c.execute("SELECT chat_id FROM msgs ORDER BY id DESC LIMIT 1").fetchone()
            if not row:
                continue
            chat_id = row["chat_id"]
            if time.time() - last_ts(chat_id) < 3 * 3600:
                continue
            msgs = [{"role": "system", "content": system_prompt()}] + history(chat_id, 8) + \
                   [{"role": "user", "content": "ابعتيله انتي رسالة من نفسك دلوقتي، سطر واحد قصير، "
                                                "من غير مقدمات ولا سلام رسمي."}]
            txt = call_openrouter(msgs) or call_gemini(msgs) or call_keyless(msgs)
            if not txt or looks_generic(txt, "رسالة من نفسك"):
                continue
            txt = clean(txt)
            add_msg(chat_id, "assistant", txt)
            send(chat_id, txt)
            set_state("pro_count", int(get_state("pro_count", "0") or 0) + 1)
        except Exception:
            log.exception("proactive failed")


# ---------------------------------------------------------------- التشغيل

def poll():
    offset = None
    log.info("polling")
    while True:
        try:
            params = {"timeout": 50, "allowed_updates": ["message"]}
            if offset:
                params["offset"] = offset
            status, data = http_json("%s/getUpdates" % API, params, timeout=70)
            if status != 200:
                data = {"ok": False, "description": "http %s" % status}
        except Exception as e:
            log.warning("poll: %s", e)
            time.sleep(3)
            continue
        if not data.get("ok"):
            log.warning("getUpdates: %s", data.get("description"))
            time.sleep(3)
            continue
        for u in data.get("result", []):
            offset = u["update_id"] + 1
            try:
                if "message" in u:
                    handle_message(u["message"])
            except Exception:
                log.exception("update failed")


def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN مش متظبط")
    init_db()
    threading.Thread(target=start_health, daemon=True).start()
    start_selfping()
    threading.Thread(target=proactive_loop, daemon=True).start()
    tg("deleteWebhook", drop_pending_updates=False)
    me = tg("getMe")
    log.info("bot @%s | openrouter=%s gemini=%s",
             (me.get("result") or {}).get("username"), bool(OPENROUTER_KEY), bool(GEMINI_KEY))
    poll()


if __name__ == "__main__":
    main()
