"""ToolboxBot - a free multi-tool Telegram bot (password generator, text tools, converters, calculators...).
Python standard library only. No API keys, no database: nothing you send is saved.
Required environment variable: BOT_TOKEN
"""
import html
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor

import tools as T
from tools import ToolError

logging.basicConfig(
    level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s"
)

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
BOT_NAME = os.environ.get("BOT_NAME", "ToolboxBot")
CONTACT = os.environ.get("CONTACT", "").strip()  # optional, e.g. @yourname - shown in /about

# key -> (icon, short button name, full name)
TOOLS = OrderedDict([
    ("case", ("🔠", "Text Case", "Text Case Converter")),
    ("count", ("🔢", "Word Counter", "Word & Character Counter")),
    ("password", ("🔐", "Password", "Password Generator")),
    ("uuid", ("🆔", "UUID", "UUID Generator")),
    ("lorem", ("📄", "Lorem Ipsum", "Lorem Ipsum Generator")),
    ("base64", ("🧬", "Base64", "Base64 Encode/Decode")),
    ("url", ("🔗", "URL Encode", "URL Encode/Decode")),
    ("hash", ("🔒", "Hash", "Hash Generator")),
    ("reverse", ("↩️", "Reverse Text", "Text Reverser")),
    ("binary", ("💻", "Text ↔ Binary", "Text ↔ Binary Converter")),
    ("bmi", ("⚖️", "BMI", "BMI Calculator")),
    ("age", ("🎂", "Age", "Age Calculator")),
    ("percent", ("📊", "Percentage", "Percentage Calculator")),
    ("random", ("🎲", "Random Number", "Random Number Generator")),
    ("slug", ("🐌", "Slug", "Slug Generator")),
    ("calc", ("🧮", "Calculator", "Calculator")),
    ("units", ("📏", "Units", "Unit Converter")),
    ("morse", ("📡", "Morse Code", "Morse Code Translator")),
    ("roman", ("🏛", "Roman Numerals", "Roman Numeral Converter")),
])
ALIASES = {
    "b64": "base64", "pw": "password", "pass": "password", "guid": "uuid", "pct": "percent",
    "rand": "random", "rev": "reverse", "bin": "binary", "len": "count", "convert": "units",
    "lipsum": "lorem", "sha": "hash", "md5": "hash", "slugify": "slug", "wordcount": "count",
}

MODES = {
    "base64": OrderedDict([("enc", "🔒 Encode"), ("dec", "🔓 Decode")]),
    "url": OrderedDict([("enc", "🔒 Encode"), ("dec", "🔓 Decode")]),
    "binary": OrderedDict([("enc", "Text → Binary"), ("dec", "Binary → Text")]),
    "morse": OrderedDict([("enc", "Text → Morse"), ("dec", "Morse → Text")]),
    "percent": OrderedDict(T.PCT_MODES),
}
MODE_HINTS = {
    ("base64", "enc"): "Send the text you want to encode.",
    ("base64", "dec"): "Send the Base64 text you want to decode.",
    ("url", "enc"): "Send the text you want to URL-encode.",
    ("url", "dec"): "Send the URL-encoded text you want to decode.",
    ("binary", "enc"): "Send the text you want to turn into binary.",
    ("binary", "dec"): "Send the binary (0s and 1s) you want to turn into text.",
    ("morse", "enc"): "Send the text you want to turn into Morse code.",
    ("morse", "dec"): "Send Morse code (dots and dashes). Use / between words.",
}
for _k, _v in T.PCT_HINTS.items():
    MODE_HINTS[("percent", _k)] = _v

PROMPTS = {
    "case": "Send the text you want to convert.",
    "count": "Send or paste your text and I'll count words, characters, sentences and more.",
    "hash": "Send any text and I'll show its MD5, SHA-1, SHA-256, SHA-512 and CRC32 hashes.",
    "reverse": "Send a text and I'll reverse it in three ways.",
    "bmi": "Send your weight and height.\n\nExamples:\n70 175  (kg and cm)\n154 lb 5ft 9in\n68kg 1.72m",
    "age": "Send your date of birth.\n\nExamples:\n1995-08-24\n24/08/1995\n24 Aug 1995",
    "slug": "Send a title or phrase and I'll turn it into a URL-friendly slug.",
    "calc": "Send a calculation.\n\nExamples:\n2+3*4\n(12.5-2)^2\nsqrt(144)\n200*15%\n\nSupports + - * / ^ % brackets and sqrt, sin, cos, tan, log, ln, abs, round, floor, ceil, pi, e.",
    "units": "Send a conversion.\n\nExamples:\n10 km to miles\n5 kg in lb\n100 f to c\n3 ft to cm",
    "roman": "Send a number (1-3999) or a Roman numeral like MCMXCIV.",
}

# =====================================================================
#  TELEGRAM API
# =====================================================================
def api(method, **params):
    req = urllib.request.Request(
        "https://api.telegram.org/bot%s/%s" % (TOKEN, method),
        data=json.dumps(params).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8")).get("result")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")
        if "message is not modified" not in body:
            logging.error("Telegram error %s on %s: %s", e.code, method, body[:200])
        return None


def esc(text):
    return html.escape(str(text), quote=False)


def btn(text, data):
    return {"text": text, "callback_data": data}


def markup(rows):
    return {"inline_keyboard": rows}


MENU_ROW = [btn("🏠 Menu", "home")]


def send(chat_id, text, reply_markup=None, html_mode=False):
    params = {"chat_id": chat_id, "text": text[:4096], "link_preview_options": {"is_disabled": True}}
    if reply_markup:
        params["reply_markup"] = reply_markup
    if html_mode:
        params["parse_mode"] = "HTML"
    return api("sendMessage", **params)


def edit(chat_id, message_id, text, reply_markup=None):
    params = {"chat_id": chat_id, "message_id": message_id, "text": text[:4096], "parse_mode": "HTML",
              "link_preview_options": {"is_disabled": True}}
    if reply_markup:
        params["reply_markup"] = reply_markup
    return api("editMessageText", **params)


# =====================================================================
#  MENU + TEXTS
# =====================================================================
def menu_markup():
    buttons = [btn("%s %s" % (v[0], v[1]), "t:" + k) for k, v in TOOLS.items()]
    return markup([buttons[i:i + 2] for i in range(0, len(buttons), 2)])


def send_menu(chat_id, text="👇 Pick a tool:"):
    send(chat_id, text, menu_markup())


def welcome_text():
    return ("👋 Welcome to %s!\n\n"
            "I'm a free toolbox with %d handy utilities.\n"
            "No sign-up, no API keys, nothing saved.\n\n"
            "👇 Pick a tool below:" % (BOT_NAME, len(TOOLS)))


def help_text():
    lines = ["🧰 %s - %d free tools\n" % (BOT_NAME, len(TOOLS)), "Open the menu with /menu or use a shortcut:\n"]
    for key, (icon, _, full) in TOOLS.items():
        lines.append("%s %s - /%s" % (icon, full, key))
    lines.append("\nQuick examples:\n/password 20\n/calc 2+3*4\n/units 10 km to miles\n/bmi 70 175\n"
                 "/age 1995-08-24\n/hash hello\n\nOther commands: /privacy /about /cancel")
    return "\n".join(lines)


PRIVACY_TEXT = (
    "🔒 Privacy\n\n"
    "• I only use what you send to give you the result, then forget it.\n"
    "• Nothing is saved to a database. No accounts, no analytics, nothing sold or shared.\n"
    "• The tool you are using (and options like password length) is kept in memory only and is cleared "
    "when you tap Menu or when the bot restarts.\n"
    "• I don't write your messages to my logs.\n"
    "• Telegram stores your chat as usual, and bot chats are not end-to-end encrypted - so please don't send "
    "real passwords or other secrets. Generated passwords are created on my server: for your most important "
    "accounts, use a password manager.\n"
    "• The Hash and Base64 tools are for learning and everyday tasks; MD5 and SHA-1 are not safe for storing passwords."
)


# =====================================================================
#  STATE
# =====================================================================
STATE = {}  # user_id -> {"tool": key, ...options}
DEFAULTS = {
    "password": {"len": 16, "sym": True, "look": True},
    "uuid": {"n": 1, "dash": True},
    "lorem": {"kind": "p", "n": 2},
}
TEXTS = OrderedDict()  # (chat_id, message_id) -> original text (for the case converter buttons)
TEXTS_LOCK = threading.Lock()


def remember(chat_id, message_id, text):
    with TEXTS_LOCK:
        TEXTS[(chat_id, message_id)] = text
        while len(TEXTS) > 500:
            TEXTS.popitem(last=False)


def recall(chat_id, message_id):
    with TEXTS_LOCK:
        return TEXTS.get((chat_id, message_id))


def get_state(uid, key):
    st = STATE.get(uid)
    if not st or st.get("tool") != key:
        st = {"tool": key}
        st.update(DEFAULTS.get(key, {}))
        if key in MODES:
            st["mode"] = next(iter(MODES[key]))
        STATE[uid] = st
    return st


# =====================================================================
#  RENDERERS FOR INTERACTIVE TOOLS (return text + keyboard)
# =====================================================================
def render_password(st, multi=False):
    count = 5 if multi else 1
    items = [T.gen_password(st["len"], st["sym"], st["look"]) for _ in range(count)]
    bits = items[0][1]
    body = "\n".join("<code>%s</code>" % esc(p) for p, _ in items)
    text = ("<b>🔐 Password Generator</b>\n\n%s\n\nLength %d · %s (about %d bits)\n"
            "<i>Tap a password to copy it.</i>" % (body, st["len"], T.strength_label(bits), bits))
    lens = [8, 12, 16, 20, 32]
    rows = [
        [btn(("✅ " if st["len"] == n else "") + str(n), "pw:L:%d" % n) for n in lens],
        [btn("Symbols %s" % ("✅" if st["sym"] else "❌"), "pw:S"),
         btn("Avoid O/0/l/1 %s" % ("✅" if not st["look"] else "❌"), "pw:K")],
        [btn("🔄 New password", "pw:N"), btn("5 at once", "pw:M")],
        MENU_ROW,
    ]
    return text, markup(rows)


def render_uuid(st):
    ids = T.gen_uuids(st["n"], st["dash"])
    body = "\n".join("<code>%s</code>" % i for i in ids)
    text = "<b>🆔 UUID Generator</b> <i>(version 4, random)</i>\n\n%s\n\n<i>Tap a UUID to copy it.</i>" % body
    rows = [
        [btn(("✅ " if st["n"] == n else "") + str(n), "uu:N:%d" % n) for n in (1, 5, 10)],
        [btn("Dashes %s" % ("✅" if st["dash"] else "❌"), "uu:D"), btn("🔄 New", "uu:R")],
        MENU_ROW,
    ]
    return text, markup(rows)


def render_lorem(st):
    text = T.gen_lorem(st["kind"], st["n"])[:3400]
    label = "%d paragraph%s" % (st["n"], "" if st["n"] == 1 else "s") if st["kind"] == "p" else "%d words" % st["n"]
    rows = [
        [btn(("✅ " if st["kind"] == "p" and st["n"] == n else "") + "¶ %d" % n, "lo:p:%d" % n) for n in (1, 2, 3, 5)],
        [btn(("✅ " if st["kind"] == "w" and st["n"] == n else "") + "%d words" % n, "lo:w:%d" % n) for n in (25, 50, 100)],
        [btn("🔄 New text", "lo:R"), MENU_ROW[0]],
    ]
    return "<b>📄 Lorem Ipsum</b> <i>(%s)</i>\n\n<pre>%s</pre>" % (label, esc(text)), markup(rows)


RANDOM_INTRO = ("<b>🎲 Random Number</b>\n\nSend a range like <code>1 100</code> "
                "(or <code>1 49 6</code> for six numbers), or tap a button.")


def random_buttons():
    return markup([
        [btn("🎲 Dice", "rn:dice"), btn("🪙 Coin", "rn:coin")],
        [btn("1-10", "rn:1:10"), btn("1-100", "rn:1:100"), btn("1-1000", "rn:1:1000")],
        MENU_ROW,
    ])


def case_markup():
    items = list(T.CASE_STYLES.items())
    rows = [[btn(label, "cs:" + key) for key, label in items[i:i + 2]] for i in range(0, len(items), 2)]
    rows.append(MENU_ROW)
    return markup(rows)


def mode_intro(key, st):
    icon, _, full = TOOLS[key]
    mode = st["mode"]
    text = "<b>%s %s</b>\n\nMode: <b>%s</b>\n\n%s" % (icon, esc(full), esc(MODES[key][mode]), esc(MODE_HINTS[(key, mode)]))
    row = [btn(("✅ " if m == mode else "") + label, "md:%s:%s" % (key, m)) for m, label in MODES[key].items()]
    rows = [row] if len(row) <= 2 else [row[:2], row[2:4], row[4:]]
    rows.append(MENU_ROW)
    return text, markup(rows)


# =====================================================================
#  OPENING TOOLS
# =====================================================================
def open_tool(chat_id, uid, key, arg=""):
    STATE.pop(uid, None)
    st = get_state(uid, key)
    if key == "password":
        m = re.search(r"\d+", arg)
        if m:
            st["len"] = max(4, min(64, int(m.group())))
        text, kb = render_password(st)
        send(chat_id, text, kb, True)
    elif key == "uuid":
        m = re.search(r"\d+", arg)
        if m:
            st["n"] = max(1, min(20, int(m.group())))
        text, kb = render_uuid(st)
        send(chat_id, text, kb, True)
    elif key == "lorem":
        m = re.search(r"(\d+)\s*(w|words?)?", arg, re.I)
        if m:
            st["kind"] = "w" if m.group(2) else "p"
            st["n"] = int(m.group(1))
            st["n"] = max(5, min(300, st["n"])) if st["kind"] == "w" else max(1, min(5, st["n"]))
        text, kb = render_lorem(st)
        send(chat_id, text, kb, True)
    elif key in MODES:
        text, kb = mode_intro(key, st)
        send(chat_id, text, kb, True)
    elif key == "random":
        send(chat_id, RANDOM_INTRO, random_buttons(), True)
    elif key == "units":
        send(chat_id, "📏 Unit Converter\n\n" + PROMPTS["units"],
             markup([[btn("📋 All units", "uh")], MENU_ROW]))
    else:
        icon, _, full = TOOLS[key]
        send(chat_id, "%s %s\n\n%s\n\nSend as many as you like, or tap Menu to leave." % (icon, full, PROMPTS[key]),
             markup([MENU_ROW]))


def parse_direct(key, text):
    """For shortcuts like /base64 hello: pick a sensible mode and strip mode words."""
    first, _, rest = text.partition(" ")
    low = first.lower()
    if key in ("base64", "url") and low in ("encode", "enc", "decode", "dec") and rest.strip():
        return ("enc" if low.startswith("enc") else "dec"), rest.strip()
    if key == "base64":
        return "enc", text
    if key == "url":
        return ("dec" if "%" in text else "enc"), text
    if key == "binary":
        bits = re.sub(r"\s", "", text)
        return ("dec" if re.fullmatch(r"[01]+", bits) and len(bits) % 8 == 0 else "enc"), text
    if key == "morse":
        return ("dec" if re.fullmatch(r"[.\-•·–—−/\s]+", text) else "enc"), text
    if key == "percent":
        if low in T.PCT_MODES and rest.strip():
            return low, rest.strip()
        return "of", text
    return None, text


# =====================================================================
#  RESULTS
# =====================================================================
def send_result(chat_id, title, body=None, code=None, rows=None, footer=None):
    parts = ["<b>%s</b>" % esc(title)]
    if body:
        parts.append(esc(body))
    if code:
        clipped = code if len(code) <= 3300 else code[:3300] + "\n…(shortened)"
        parts.append("<pre>%s</pre>" % esc(clipped))
    if footer:
        parts.append("<i>%s</i>" % esc(footer))
    send(chat_id, "\n".join(parts), markup((rows or []) + [MENU_ROW]), True)


def process_text(chat_id, uid, text):
    st = STATE.get(uid)
    if not st:
        send_menu(chat_id)
        return
    key = st["tool"]
    again = "Send more, or tap Menu."
    try:
        if key == "case":
            preview = text if len(text) <= 120 else text[:120] + "…"
            m = send(chat_id, "🔠 <b>Text Case Converter</b>\n\nChoose a style for:\n<i>%s</i>" % esc(preview),
                     case_markup(), True)
            if m and "message_id" in m:
                remember(chat_id, m["message_id"], text)
        elif key == "count":
            send_result(chat_id, "📊 Text statistics", code=T.count_stats(text), footer=again)
        elif key == "hash":
            lines = ["<b>🔒 Hashes</b>", ""]
            for name, value in T.hash_digests(text):
                lines.append("<b>%s</b>\n<code>%s</code>" % (esc(name), esc(value)))
            lines.append("\n<i>MD5 and SHA-1 are not safe for storing passwords. Send more text, or tap Menu.</i>")
            send(chat_id, "\n".join(lines), markup([MENU_ROW]), True)
        elif key == "reverse":
            lines = ["<b>↩️ Reversed text</b>", ""]
            for name, value in T.reverse_variants(text):
                lines.append("<b>%s</b>\n<code>%s</code>" % (esc(name), esc(value[:1000])))
            lines.append("\n<i>%s</i>" % again)
            send(chat_id, "\n".join(lines), markup([MENU_ROW]), True)
        elif key in ("base64", "url", "binary", "morse"):
            mode = st.get("mode", "enc")
            fn = {
                ("base64", "enc"): T.b64_encode, ("base64", "dec"): T.b64_decode,
                ("url", "enc"): T.url_encode, ("url", "dec"): T.url_decode,
                ("binary", "enc"): T.text_to_binary, ("binary", "dec"): T.binary_to_text,
                ("morse", "enc"): T.morse_encode, ("morse", "dec"): T.morse_decode,
            }[(key, mode)]
            title = "%s %s - %s" % (TOOLS[key][0], TOOLS[key][1], MODES[key][mode])
            send_result(chat_id, title, code=fn(text), rows=[[btn("🔁 Switch mode", "op:" + key)]], footer=again)
        elif key == "percent":
            mode = st.get("mode", "of")
            send_result(chat_id, "📊 " + T.PCT_MODES[mode], code=T.percent_calc(mode, text),
                        rows=[[btn("🔁 Switch mode", "op:percent")]], footer=again)
        elif key == "bmi":
            send_result(chat_id, "⚖️ BMI result", code=T.bmi_calc(text), footer=again)
        elif key == "age":
            send_result(chat_id, "🎂 Age result", code=T.age_calc(text), footer=again)
        elif key == "slug":
            hyphen, underscore = T.make_slug(text)
            send(chat_id, "<b>🐌 Slug</b>\n\n<code>%s</code>\n<code>%s</code>\n\n<i>%s</i>" %
                 (esc(hyphen), esc(underscore), again), markup([MENU_ROW]), True)
        elif key == "calc":
            result = T.calculate(text)
            send(chat_id, "<b>🧮 Calculator</b>\n\n%s =\n<code>%s</code>\n\n<i>%s</i>" %
                 (esc(text.strip()[:100]), esc(result), again), markup([MENU_ROW]), True)
        elif key == "units":
            send_result(chat_id, "📏 Conversion", code=T.convert_units(text), footer=again,
                        rows=[[btn("📋 All units", "uh")]])
        elif key == "roman":
            send_result(chat_id, "🏛 Roman numerals", code=T.roman_convert(text), footer=again)
        elif key == "random":
            lo, hi, nums = T.random_numbers(text)
            body = ", ".join(str(n) for n in nums)
            send(chat_id, "<b>🎲 Random number%s</b> <i>(%d to %d)</i>\n\n<code>%s</code>" %
                 ("s" if len(nums) > 1 else "", lo, hi, esc(body)),
                 markup([[btn("🔄 Again", "ra:%d:%d:%d" % (lo, hi, len(nums)))], MENU_ROW]), True)
        else:
            send_menu(chat_id)
    except ToolError as e:
        send(chat_id, "⚠️ %s" % e, markup([MENU_ROW]))
    except Exception:
        logging.exception("Tool %s failed", key)
        send(chat_id, "⚠️ Something went wrong with that one. Please try again.", markup([MENU_ROW]))


# =====================================================================
#  COMMANDS + CALLBACKS
# =====================================================================
def run_tool_command(chat_id, uid, key, arg):
    if not arg:
        open_tool(chat_id, uid, key)
        return
    if key in ("password", "uuid", "lorem"):
        open_tool(chat_id, uid, key, arg)
        return
    STATE.pop(uid, None)
    st = get_state(uid, key)
    if key == "case":
        first, _, rest = arg.partition(" ")
        if first.lower() in T.CASE_STYLES and rest.strip():
            try:
                send_result(chat_id, "🔠 " + T.CASE_STYLES[first.lower()],
                            code=T.convert_case(rest.strip(), first.lower()))
            except ToolError as e:
                send(chat_id, "⚠️ %s" % e)
            return
    elif key in MODES:
        mode, arg = parse_direct(key, arg)
        st["mode"] = mode
    elif key == "random":
        pass
    process_text(chat_id, uid, arg)


def on_command(chat_id, uid, cmd, arg):
    if cmd in ("start", "menu"):
        STATE.pop(uid, None)
        send(chat_id, welcome_text() if cmd == "start" else "👇 Pick a tool:", menu_markup())
    elif cmd in ("help", "tools"):
        send(chat_id, help_text(), menu_markup())
    elif cmd == "privacy":
        send(chat_id, PRIVACY_TEXT, markup([MENU_ROW]))
    elif cmd == "about":
        text = "%s - a free multi-tool bot with %d utilities. No sign-up, no API keys, nothing saved." % (BOT_NAME, len(TOOLS))
        if CONTACT:
            text += "\nContact: %s" % CONTACT
        send(chat_id, text, markup([MENU_ROW]))
    elif cmd == "cancel":
        STATE.pop(uid, None)
        send(chat_id, "Okay, cancelled. 👇 Pick a tool:", menu_markup())
    else:
        key = ALIASES.get(cmd, cmd)
        if key in TOOLS:
            run_tool_command(chat_id, uid, key, arg)


def do_random(kind, lo=1, hi=100):
    if kind == "dice":
        return "🎲 You rolled a <b>%d</b>" % (1 + secrets.randbelow(6))
    if kind == "coin":
        return "🪙 <b>%s</b>" % ("Heads" if secrets.randbelow(2) == 0 else "Tails")
    n = lo + secrets.randbelow(hi - lo + 1)
    return "🎲 %d to %d: <b>%d</b>" % (lo, hi, n)


def on_callback(cb):
    api("answerCallbackQuery", callback_query_id=cb["id"])
    data = cb.get("data", "")
    message = cb.get("message")
    if not message:
        return
    chat_id = message["chat"]["id"]
    mid = message["message_id"]
    uid = cb["from"]["id"]
    parts = data.split(":")
    kind = parts[0]

    if data == "home":
        STATE.pop(uid, None)
        send_menu(chat_id)
    elif kind == "t" and len(parts) == 2 and parts[1] in TOOLS:
        open_tool(chat_id, uid, parts[1])
    elif kind == "op" and len(parts) == 2 and parts[1] in MODES:
        st = get_state(uid, parts[1])
        text, kb = mode_intro(parts[1], st)
        send(chat_id, text, kb, True)
    elif kind == "md" and len(parts) == 3 and parts[1] in MODES and parts[2] in MODES[parts[1]]:
        st = get_state(uid, parts[1])
        if st.get("mode") != parts[2]:
            st["mode"] = parts[2]
            text, kb = mode_intro(parts[1], st)
            edit(chat_id, mid, text, kb)
    elif kind == "cs" and len(parts) == 2 and parts[1] in T.CASE_STYLES:
        original = recall(chat_id, mid)
        if original is None:
            send(chat_id, "I no longer have that text. Please send it again.", markup([MENU_ROW]))
            return
        result = T.convert_case(original, parts[1])
        clipped = result if len(result) <= 3300 else result[:3300] + "\n…(shortened)"
        m = send(chat_id, "<b>🔠 %s</b>\n<pre>%s</pre>\n<i>Pick another style for the same text:</i>" %
                 (esc(T.CASE_STYLES[parts[1]]), esc(clipped)), case_markup(), True)
        if m and "message_id" in m:
            remember(chat_id, m["message_id"], original)
    elif kind == "pw":
        st = get_state(uid, "password")
        multi = False
        if parts[1] == "L" and len(parts) == 3 and parts[2].isdigit():
            st["len"] = max(4, min(64, int(parts[2])))
        elif parts[1] == "S":
            st["sym"] = not st["sym"]
        elif parts[1] == "K":
            st["look"] = not st["look"]
        elif parts[1] == "M":
            multi = True
        text, kb = render_password(st, multi)
        edit(chat_id, mid, text, kb)
    elif kind == "uu":
        st = get_state(uid, "uuid")
        if parts[1] == "N" and len(parts) == 3 and parts[2].isdigit():
            st["n"] = max(1, min(20, int(parts[2])))
        elif parts[1] == "D":
            st["dash"] = not st["dash"]
        text, kb = render_uuid(st)
        edit(chat_id, mid, text, kb)
    elif kind == "lo":
        st = get_state(uid, "lorem")
        if parts[1] in ("p", "w") and len(parts) == 3 and parts[2].isdigit():
            st["kind"], st["n"] = parts[1], int(parts[2])
        text, kb = render_lorem(st)
        edit(chat_id, mid, text, kb)
    elif kind == "rn":
        get_state(uid, "random")
        if parts[1] in ("dice", "coin"):
            result = do_random(parts[1])
        elif len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            result = do_random("range", int(parts[1]), int(parts[2]))
        else:
            return
        edit(chat_id, mid, RANDOM_INTRO + "\n\n" + result, random_buttons())
    elif kind == "ra" and len(parts) == 4:
        try:
            lo, hi, count = int(parts[1]), int(parts[2]), int(parts[3])
            _, _, nums = T.random_numbers("%d %d %d" % (lo, hi, count))
        except (ValueError, ToolError):
            return
        edit(chat_id, mid, "<b>🎲 Random number%s</b> <i>(%d to %d)</i>\n\n<code>%s</code>" %
             ("s" if len(nums) > 1 else "", lo, hi, ", ".join(str(n) for n in nums)),
             markup([[btn("🔄 Again", "ra:%d:%d:%d" % (lo, hi, count))], MENU_ROW]))
    elif data == "uh":
        send(chat_id, "📏 Supported units\n\n" + T.units_help() + "\n\nExample: 10 km to miles", markup([MENU_ROW]))


def on_message(msg):
    if "from" not in msg or msg["from"].get("is_bot"):
        return
    chat = msg["chat"]
    chat_id = chat["id"]
    uid = msg["from"]["id"]
    private = chat.get("type") == "private"
    text = (msg.get("text") or "").strip()
    if text.startswith("/"):
        parts = text.split(None, 1)
        cmd = parts[0][1:].split("@")[0].lower()
        on_command(chat_id, uid, cmd, parts[1].strip() if len(parts) > 1 else "")
        return
    if not private:
        return  # in groups only commands are handled
    if not text:
        send_menu(chat_id, "I work with text messages. 👇 Pick a tool:")
        return
    st = STATE.get(uid)
    if st and st.get("tool"):
        process_text(chat_id, uid, text)
    else:
        send_menu(chat_id, "👇 Pick a tool to get started:")


USER_LOCKS = defaultdict(threading.Lock)


def handle_update(update):
    try:
        if "message" in update:
            uid = update["message"].get("from", {}).get("id", 0)
            with USER_LOCKS[uid]:
                on_message(update["message"])
        elif "callback_query" in update:
            uid = update["callback_query"]["from"]["id"]
            with USER_LOCKS[uid]:
                on_callback(update["callback_query"])
    except Exception:
        logging.exception("Error while handling update")


def description():
    return ("🧰 A free toolbox with %d handy utilities: password & UUID generators, text case converter, "
            "word counter, Base64/URL/hash tools, BMI, age and percentage calculators, unit converter and more.\n\n"
            "No sign-up, no API keys, nothing saved. Tap Start!" % len(TOOLS))


def main():
    logging.info("%s starting (standard library only, no pip needed)", BOT_NAME)
    if not TOKEN:
        sys.exit("Set the BOT_TOKEN environment variable first.")
    api("deleteWebhook")
    me = api("getMe")
    if me:
        logging.info("Logged in as @%s", me.get("username"))
    else:
        logging.error("Could not log in. Check that BOT_TOKEN is correct.")
    commands = [("menu", "Open the tool menu")]
    commands += [(k, v[2][:60]) for k, v in TOOLS.items()]
    commands += [("help", "List all tools"), ("privacy", "How your data is handled"), ("cancel", "Back to the menu")]
    api("setMyCommands", commands=[{"command": c, "description": d} for c, d in commands])
    api("setMyDescription", description=description())
    api("setMyShortDescription", short_description="Free toolbox: passwords, text tools, converters & calculators. No sign-up.")
    logging.info("%s is running...", BOT_NAME)

    pool = ThreadPoolExecutor(max_workers=8)
    offset = None
    while True:
        params = {"timeout": 30, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            params["offset"] = offset
        try:
            updates = api("getUpdates", **params)
        except Exception as e:
            logging.error("Network error: %s", e)
            time.sleep(5)
            continue
        if updates is None:
            time.sleep(5)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            pool.submit(handle_update, update)


if __name__ == "__main__":
    main()
