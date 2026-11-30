import requests, time
UA = "Mozilla/5.0 (compatible; GetAceOfferScout/1.0)"
sub = "cscareerquestions"
urls = [
    f"https://www.reddit.com/r/{sub}/new.rss?limit=25",
    f"https://www.reddit.com/r/{sub}/new/.rss?limit=25",
    f"https://old.reddit.com/r/{sub}/new/.rss?limit=25",
    f"https://www.reddit.com/r/{sub}/.rss?limit=25",
    f"https://www.reddit.com/r/{sub}/new.json?limit=25",
    f"https://api.reddit.com/r/{sub}/new?limit=25",
]
headers_list = [
    ("identifiable", {"User-Agent": UA}),
    ("browser-ua", {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", "Accept":"application/atom+xml,application/xml,text/xml,*/*"}),
]
for hname, headers in headers_list:
    print(f"--- UA: {hname} ---")
    for u in urls:
        try:
            r = requests.get(u, headers=headers, timeout=15)
            print(f"  {r.status_code} {u} (len={len(r.content)})")
        except Exception as e:
            print(f"  ERR {u}: {type(e).__name__}")
        time.sleep(1)
