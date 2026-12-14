"""Poll public job feeds, filter for early-career software roles, alert on Telegram."""
import email, email.utils, html, imaplib, json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).parent
CFG = json.loads((ROOT / "config.json").read_text())
STATE = ROOT / "state.json"


def get(url, data=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "job-agent/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def stamp(v):
    """Feed date (ISO text or epoch milliseconds) to epoch seconds, or None."""
    try:
        if isinstance(v, (int, float)):
            return v / 1000
        d = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        return d.replace(tzinfo=d.tzinfo or timezone.utc).timestamp()
    except (AttributeError, ValueError):
        return None


def job(uid, title, company, location, url, desc="", remote=False, posted=None):
    text = re.sub(r"<[^>]+>", " ", html.unescape(desc or ""))
    return dict(id=uid, title=(title or "").strip(), company=company or "?",
                location=location or "", url=url, desc=text, remote=remote, posted=stamp(posted))


def greenhouse(c):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{c}/jobs?content=true")
    return [job(f"gh:{j['id']}", j["title"], c, (j.get("location") or {}).get("name"),
                j["absolute_url"], j.get("content"), posted=j.get("first_published")) for j in d["jobs"]]


def lever(c):
    d = get(f"https://api.lever.co/v0/postings/{c}?mode=json")
    return [job(f"lv:{j['id']}", j["text"], c, j.get("categories", {}).get("location"),
                j.get("applyUrl") or j["hostedUrl"],
                " ".join([j.get("descriptionPlain") or ""] +
                         [x.get("content", "") for x in j.get("lists", [])]),
                j.get("workplaceType") == "remote", j.get("createdAt")) for j in d]


def ashby(c):
    d = get(f"https://api.ashbyhq.com/posting-api/job-board/{c}")
    return [job(f"as:{j['id']}", j["title"], c, j.get("location"), j.get("applyUrl") or j["jobUrl"],
                j.get("descriptionPlain"), j.get("isRemote"), j.get("publishedAt")) for j in d["jobs"]]


def remotive():
    d = get("https://remotive.com/api/remote-jobs?category=software-dev")
    return [job(f"rm:{j['id']}", j["title"], j["company_name"], j.get("candidate_required_location"),
                j["url"], j.get("description"), True, j.get("publication_date")) for j in d["jobs"]]


def jobicy():
    d = get("https://jobicy.com/api/v2/remote-jobs?count=50&industry=dev")
    return [job(f"jc:{j['id']}", j["jobTitle"], j["companyName"], j.get("jobGeo"),
                j["url"], j.get("jobDescription"), True, j.get("pubDate")) for j in d["jobs"]]


def adzuna():
    app_id, key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not (app_id and key):
        return []
    q = urllib.parse.urlencode({"app_id": app_id, "app_key": key, "results_per_page": 50,
                                "category": "it-jobs", "sort_by": "date", "max_days_old": 2})
    d = get(f"https://api.adzuna.com/v1/api/jobs/in/search/1?{q}")
    return [job(f"az:{j['id']}", j["title"], j.get("company", {}).get("display_name"),
                j.get("location", {}).get("display_name", "") + ", India",
                j["redirect_url"], j.get("description"), posted=j.get("created")) for j in d["results"]]


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.href, self.text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href, self.text = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self.href:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            self.links.append((self.href, " ".join(" ".join(self.text).split())))
            self.href = None


def naukri_jobs(raw):
    """Job links from one Naukri alert email."""
    msg = email.message_from_bytes(raw)
    try:
        sent = email.utils.parsedate_to_datetime(msg["Date"]).timestamp() * 1000
    except (TypeError, ValueError):
        sent = None
    parser = Links()
    for part in msg.walk():
        if part.get_content_type() == "text/html":
            parser.feed(part.get_payload(decode=True).decode(
                part.get_content_charset() or "utf-8", "replace"))
    out = []
    for url, title in parser.links:
        host = urllib.parse.urlparse(url).hostname or ""
        if title and (host == "naukri.com" or host.endswith(".naukri.com")):
            out.append(job(f"nk:{title.lower()}", title, "Naukri alert", "India (see link)",
                           url, posted=sent))
    return out


def naukri():
    user, password = os.getenv("GMAIL_ADDRESS"), os.getenv("GMAIL_APP_PASSWORD")
    if not (user and password):
        return []
    since = (datetime.now() - timedelta(days=2)).strftime("%d-%b-%Y")
    with imaplib.IMAP4_SSL("imap.gmail.com") as box:
        box.login(user, password)
        box.select("INBOX", readonly=True)
        _, data = box.search(None, "FROM", '"naukri"', "SINCE", since)
        out = []
        for num in data[0].split():
            _, parts = box.fetch(num, "(BODY.PEEK[])")
            sender = email.utils.parseaddr(email.message_from_bytes(parts[0][1])["From"])[1]
            if sender.lower().endswith(("@naukri.com", ".naukri.com")):
                out += naukri_jobs(parts[0][1])
    return out


def has(words, text):
    return any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", text) for w in words)


def matches(j):
    title, loc = j["title"].lower(), j["location"].lower()
    if j["posted"] and time.time() - j["posted"] > CFG["max_age_hours"] * 3600:
        return False
    if not has(CFG["include"], title) or has(CFG["exclude"], title):
        return False
    remote = j["remote"] or "remote" in loc
    if not has(CFG["india_locations"], loc):
        if not (remote and has(CFG["remote_ok_regions"], loc)):
            return False
    # Reject if the lowest "N years experience" asked for exceeds the limit.
    years = [int(n) for n in re.findall(
        r"(\d{1,2})\s*(?:\+|(?:-|–|to)\s*\d{1,2})?\s*\+?\s*(?:years?|yrs?)[^.]{0,40}?experience",
        j["desc"].lower())]
    return not years or min(years) <= CFG["max_experience_years"]


def age(j):
    if not j["posted"]:
        return "Posting date unknown"
    hours = max(0, int((time.time() - j["posted"]) / 3600))
    word = "Alert emailed" if j["id"].startswith("nk:") else "Posted"
    return f"{word} {hours}h ago" if hours else f"{word} under 1h ago"


def send(text):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        print(text)
        return False
    get(f"https://api.telegram.org/bot{token}/sendMessage", urllib.parse.urlencode(
        {"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode())
    time.sleep(1)
    return True


def main():
    state = json.loads(STATE.read_text()) if STATE.exists() else {"seen": {}, "last": {}}
    now = time.time()
    # (name, function, minimum hours between calls)
    sources = [(f"{kind}:{c}", lambda f=f, c=c: f(c), 0)
               for kind, f in (("greenhouse", greenhouse), ("lever", lever), ("ashby", ashby))
               for c in CFG[kind]]
    sources += [("remotive", remotive, 6), ("jobicy", jobicy, 6), ("adzuna", adzuna, 1), ("naukri", naukri, 0)]

    jobs, ok = [], 0
    for name, fetch, hours in sources:
        if now - state["last"].get(name, 0) < hours * 3600:
            continue
        try:
            found = fetch()
            print(f"OK   {name}: {len(found)} jobs")
            jobs += found
            ok += 1
            state["last"][name] = now
        except Exception as e:  # one broken feed must not stop the others
            print(f"FAIL {name}: {type(e).__name__} {getattr(e, 'code', '')}")

    new, keys = [], set()
    for j in jobs:
        key = f"{j['company']}|{j['title']}|{j['location']}".lower()
        if j["id"] in state["seen"] or key in keys or not matches(j):
            continue
        keys.add(key)
        new.append(j)

    new.sort(key=lambda j: j["posted"] or 0, reverse=True)
    print(f"{len(new)} new matching jobs")
    delivered = 0
    for j in new[:20]:  # the rest goes out on later runs
        try:
            if send(f"{j['title']}\n{j['company']} | {j['location']}\n{age(j)}\nApply: {j['url']}"):
                state["seen"][j["id"]] = now
                delivered += 1
        except Exception as e:
            print(f"Telegram failed: {type(e).__name__} {getattr(e, 'code', '')}")
            break
    state["seen"] = {k: v for k, v in state["seen"].items() if now - v < 120 * 86400}
    STATE.write_text(json.dumps(state))
    print(f"sent {delivered}")
    if sources and ok == 0:
        sys.exit("No source could be read")


if __name__ == "__main__":
    main()
