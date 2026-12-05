#!/usr/bin/env python3
"""YouTube Data/Analytics API helper for The Long Way Round.

Secrets live in /mnt/project-files/channel/.secrets/ (client.json, token.json), never printed.

  yt_api.py auth-url                      print the consent URL (redirect http://localhost:8765)
  yt_api.py exchange "<redirected URL>"   store the refresh token from the code in that URL
  yt_api.py whoami                        channel id and title the token belongs to
  yt_api.py upload VIDEO META.json [--thumb T.jpg]
        META.json: {"title","description","tags":[],"categoryId":"19","defaultLanguage":"en",
                    "privacyStatus":"private","publishAt":"2026-12-11T11:00:00Z",
                    "containsSyntheticMedia":true,"madeForKids":false}
  yt_api.py thumb VIDEO_ID T.jpg
  yt_api.py stats [VIDEO_ID ...]          views/likes/comments per video
  yt_api.py analytics START END           channel daily views, watch time, avg duration, subs
  yt_api.py video-analytics VIDEO_ID START END   per-video retention-ish metrics
  yt_api.py comments [--all]              unanswered top-level comments on the channel (JSON)
  yt_api.py reply COMMENT_ID "text"       reply to a top-level comment
"""
import json, os, sys, time, urllib.parse, urllib.request, urllib.error
from pathlib import Path

SEC = Path("/mnt/project-files/channel/.secrets")
CLIENT, TOKEN = SEC / "client.json", SEC / "token.json"
REDIRECT = "http://localhost:8765"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.force-ssl",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]
CHANNEL_ID = "UCEGeMcvWk-jAzIE56J4t47g"


def client():
    c = json.loads(CLIENT.read_text())
    c = c.get("installed") or c.get("web") or c
    return c["client_id"], c["client_secret"]


def http(method, url, data=None, headers=None, raw=None):
    h = dict(headers or {})
    body = raw
    if data is not None:
        body = json.dumps(data).encode(); h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            txt = r.read().decode() or "{}"
            return r.status, dict(r.headers), json.loads(txt) if txt.strip().startswith(("{", "[")) else txt
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()[:2000]


def save_token(t):
    SEC.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(json.dumps(t)); os.chmod(TOKEN, 0o600)


def access_token():
    t = json.loads(TOKEN.read_text())
    if t.get("expires_at", 0) > time.time() + 60:
        return t["access_token"]
    cid, sec = client()
    body = urllib.parse.urlencode({"client_id": cid, "client_secret": sec, "refresh_token": t["refresh_token"],
                                   "grant_type": "refresh_token"}).encode()
    s, _, r = http("POST", "https://oauth2.googleapis.com/token", raw=body,
                   headers={"Content-Type": "application/x-www-form-urlencoded"})
    if s != 200:
        sys.exit(f"REFRESH FAILED {s}: {r}  -> Pierre must re-consent (auth-url)")
    t["access_token"] = r["access_token"]; t["expires_at"] = time.time() + r.get("expires_in", 3600)
    save_token(t)
    return t["access_token"]


def api(method, path, params=None, data=None, base="https://www.googleapis.com/youtube/v3/"):
    url = base + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
    s, h, r = http(method, url, data=data, headers={"Authorization": "Bearer " + access_token()})
    if s >= 300:
        sys.exit(f"API {method} {path} -> {s}: {r}")
    return r


def cmd_auth_url():
    cid, _ = client()
    q = {"client_id": cid, "redirect_uri": REDIRECT, "response_type": "code", "scope": " ".join(SCOPES),
         "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"}
    print("https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(q))


def cmd_exchange(url):
    code = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("code", [url])[0]
    cid, sec = client()
    body = urllib.parse.urlencode({"code": code, "client_id": cid, "client_secret": sec,
                                   "redirect_uri": REDIRECT, "grant_type": "authorization_code"}).encode()
    s, _, r = http("POST", "https://oauth2.googleapis.com/token", raw=body,
                   headers={"Content-Type": "application/x-www-form-urlencoded"})
    if s != 200 or "refresh_token" not in r:
        sys.exit(f"EXCHANGE FAILED {s}: {r if s != 200 else 'no refresh_token'}")
    save_token({"refresh_token": r["refresh_token"], "access_token": r["access_token"],
                "expires_at": time.time() + r.get("expires_in", 3600), "scope": r.get("scope")})
    print("token stored; scopes:", r.get("scope"))


def cmd_whoami():
    r = api("GET", "channels", {"part": "snippet,statistics", "mine": "true"})
    for c in r.get("items", []):
        print(c["id"], c["snippet"]["title"], c["statistics"])


def cmd_thumb(vid, path):
    data = Path(path).read_bytes()
    url = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set?" + urllib.parse.urlencode({"videoId": vid, "uploadType": "media"})
    s, _, r = http("POST", url, raw=data, headers={"Authorization": "Bearer " + access_token(),
                                                   "Content-Type": "image/jpeg" if path.lower().endswith(("jpg", "jpeg")) else "image/png"})
    print("thumbnail", s, "" if s < 300 else r)


def cmd_upload(video, meta_path, thumb=None):
    m = json.loads(Path(meta_path).read_text())
    status = {"privacyStatus": m.get("privacyStatus", "private"), "selfDeclaredMadeForKids": m.get("madeForKids", False),
              "containsSyntheticMedia": m.get("containsSyntheticMedia", True), "embeddable": True, "license": "youtube"}
    if m.get("publishAt"):
        status["privacyStatus"] = "private"; status["publishAt"] = m["publishAt"]
    body = {"snippet": {"title": m["title"], "description": m["description"], "tags": m.get("tags", []),
                        "categoryId": m.get("categoryId", "19"), "defaultLanguage": m.get("defaultLanguage", "en"),
                        "defaultAudioLanguage": m.get("defaultLanguage", "en")}, "status": status}
    size = os.path.getsize(video)
    init = "https://www.googleapis.com/upload/youtube/v3/videos?" + urllib.parse.urlencode(
        {"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "true"})
    s, h, r = http("POST", init, data=body, headers={"Authorization": "Bearer " + access_token(),
                                                     "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)})
    if s != 200:
        sys.exit(f"UPLOAD INIT {s}: {r}")
    loc = h.get("Location") or h.get("location")
    CH = 32 * 1024 * 1024
    off = 0
    with open(video, "rb") as f:
        while off < size:
            f.seek(off); chunk = f.read(CH); end = off + len(chunk) - 1
            for attempt in range(6):
                s, h, r = http("PUT", loc, raw=chunk, headers={"Authorization": "Bearer " + access_token(),
                                                               "Content-Range": f"bytes {off}-{end}/{size}"})
                if s in (200, 201, 308):
                    break
                time.sleep(2 ** attempt)
            else:
                sys.exit(f"UPLOAD CHUNK FAILED {s}: {r}")
            if s in (200, 201):
                off = size; break
            rng = h.get("Range") or h.get("range")
            off = int(rng.split("-")[1]) + 1 if rng else 0
            print(f"uploaded {off/size:.0%}", flush=True)
    vid = r["id"]
    print("VIDEO_ID", vid, "status:", r.get("status"))
    if thumb:
        cmd_thumb(vid, thumb)
    return vid


def cmd_stats(ids):
    if not ids:
        up = api("GET", "channels", {"part": "contentDetails", "mine": "true"})["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        ids = [i["contentDetails"]["videoId"] for i in api("GET", "playlistItems", {"part": "contentDetails", "playlistId": up, "maxResults": 50})["items"]]
    r = api("GET", "videos", {"part": "snippet,statistics,status", "id": ",".join(ids)})
    print(json.dumps([{"id": v["id"], "title": v["snippet"]["title"], "published": v["snippet"]["publishedAt"],
                       "privacy": v["status"]["privacyStatus"], **v["statistics"]} for v in r["items"]], indent=1))


def cmd_analytics(start, end, video=None):
    p = {"ids": "channel==MINE", "startDate": start, "endDate": end,
         "metrics": "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,likes,comments,shares"}
    if video:
        p["filters"] = "video==" + video
    else:
        p["dimensions"] = "day"
    print(json.dumps(api("GET", "reports", p, base="https://youtubeanalytics.googleapis.com/v2/"), indent=1))
    if video:
        p2 = {"ids": "channel==MINE", "startDate": start, "endDate": end, "filters": "video==" + video,
              "dimensions": "elapsedVideoTimeRatio", "metrics": "audienceWatchRatio,relativeRetentionPerformance"}
        print(json.dumps(api("GET", "reports", p2, base="https://youtubeanalytics.googleapis.com/v2/"), indent=1))
        p3 = {"ids": "channel==MINE", "startDate": start, "endDate": end, "filters": "video==" + video,
              "dimensions": "insightTrafficSourceType", "metrics": "views"}
        print(json.dumps(api("GET", "reports", p3, base="https://youtubeanalytics.googleapis.com/v2/"), indent=1))


def cmd_comments(all_=False):
    r = api("GET", "commentThreads", {"part": "snippet,replies", "allThreadsRelatedToChannelId": CHANNEL_ID,
                                      "maxResults": 100, "order": "time", "textFormat": "plainText"})
    out = []
    for t in r.get("items", []):
        top = t["snippet"]["topLevelComment"]
        replied = any(c["snippet"].get("authorChannelId", {}).get("value") == CHANNEL_ID
                      for c in t.get("replies", {}).get("comments", []))
        if all_ or not replied:
            out.append({"id": top["id"], "video": t["snippet"]["videoId"], "author": top["snippet"]["authorDisplayName"],
                        "text": top["snippet"]["textDisplay"], "published": top["snippet"]["publishedAt"], "replied": replied})
    print(json.dumps(out, indent=1, ensure_ascii=False))


def cmd_reply(cid, text):
    r = api("POST", "comments", {"part": "snippet"}, data={"snippet": {"parentId": cid, "textOriginal": text}})
    print("replied", r["id"])


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a: sys.exit(__doc__)
    c = a[0]
    if c == "auth-url": cmd_auth_url()
    elif c == "exchange": cmd_exchange(a[1])
    elif c == "whoami": cmd_whoami()
    elif c == "upload":
        t = a[a.index("--thumb") + 1] if "--thumb" in a else None
        cmd_upload(a[1], a[2], t)
    elif c == "thumb": cmd_thumb(a[1], a[2])
    elif c == "stats": cmd_stats(a[1:])
    elif c == "analytics": cmd_analytics(a[1], a[2])
    elif c == "video-analytics": cmd_analytics(a[2], a[3], a[1])
    elif c == "comments": cmd_comments("--all" in a)
    elif c == "reply": cmd_reply(a[1], a[2])
    else: sys.exit(__doc__)
