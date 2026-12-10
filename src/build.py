import argparse
import functools
import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader

HEADERS = [
    "home",
    "research",
    "publications",
    "team",
    "news",
    "teaching",
    "workshops",
    "tools",
    "jobs",
]

# Nav labels that differ from title case (product acronyms).
LABELS = {
    "chaos": "CHAOS",
    "loop": "LOOP",
    "tools": "Data and Tools",
}

# Nav entries that leave the static site (apps served alongside it). On
# entropy4energy.ai, Data and Tools goes to s4e.ai, which serves the tools.
EXTERNAL_LINKS: dict[str, str] = {"tools": "https://s4e.ai/tools"}

# The same sources build two sites. The lab pages are canonical to
# entropy4energy.ai; the tools pages are canonical to s4e.ai, which serves the
# whole build at its root. Each host gets its own robots.txt and sitemap naming
# only the pages that belong to it, so neither advertises the other's URLs.
# Pages are listed in crawl-priority order. fusion-mirrors is absent on purpose:
# it carries a noindex tag until the data are released.
LAB_HOST = "https://entropy4energy.ai/"
TOOLS_HOST = "https://s4e.ai/"
SITEMAP = {
    LAB_HOST: [
        ("", 1.0),
        ("research", 0.9),
        ("publications", 0.9),
        ("team", 0.8),
        ("workshops", 0.8),
        ("teaching", 0.7),
        ("news", 0.7),
        ("jobs", 0.7),
        ("synthesizability-game", 0.6),
    ],
    TOOLS_HOST: [
        ("tools", 0.9),
    ],
}

BASE_PATH = Path(__file__).parent
DATA_DIR = BASE_PATH / "data"
TEMPLATE_DIR = BASE_PATH / "templates"


def format_date(input_date: date | list[date] | list[list[int]] | list[int]) -> str:
    date_range: list[date] = []
    bad_type = False
    if isinstance(input_date, date):
        date_range = [input_date]
    elif isinstance(input_date, list):
        if all(isinstance(d, int) for d in input_date) and len(input_date) == 3:
            date_range = [date(*input_date)]
        elif all(isinstance(d, date) for d in input_date):
            date_range = input_date.copy()
        elif (
            all(isinstance(d, list) for d in input_date)
            and all(isinstance(i, int) for d in input_date for i in d)
            and all(len(d) == 3 for d in input_date)
        ):
            date_range = [date(*d) for d in input_date]
        else:
            bad_type = True
    else:
        bad_type = True
    if bad_type:
        raise TypeError(f"Input dates have incorrect type or length. {input_date=}")
    if len(date_range) == 2:
        begin, end = date_range
        if begin.year != end.year:
            return f'{begin.strftime("%b %d, %Y")} &ndash;{end.strftime("%b %d, %Y")}'
        elif begin.month != end.month:
            return f'{begin.strftime("%b %d")} &ndash;{end.strftime("%b %d, %Y")}'
        else:
            return f'{begin.strftime("%b %d")}&ndash;{end.strftime("%d, %Y")}'
    else:
        return date_range[0].strftime("%b %d, %Y")


def process_home(data: dict[str, Any]):
    for slide in data["home"]["slides"]:
        slide["date"] = format_date(slide["date"])
    # Slideshow indicators cannot accommodate more than 8 slides
    # for small display sizes
    nslides_max = 8
    img_base = BASE_PATH / "media" / "publications"
    slides = []
    for pub in data["publications"]["journal"]:
        if "doi" in pub:
            pub["url"] = f"https://doi.org/{pub['doi']}"
        elif "arxiv" in pub:
            pub["url"] = f"https://arxiv.org/abs/{pub['arxiv']}"
        elif "url" not in pub:
            continue

        if "filename" not in pub:
            continue
        img_name = image_for(img_base, pub["filename"])
        if img_name is None:
            continue

        slide = {
            "img": f"media/publications/{img_name}{media_version(img_base, img_name)}",
            "text": pub["title"],
            "url": pub["url"],
        }
        slides.append(slide)
        if len(slides) == nslides_max:
            break
    data["slideshow_publications"] = slides


# Jobs deadlines are Eastern Time: a posting stays open through the end of its
# closing day in Baltimore, wherever the site is built or read.
JOBS_TZ = ZoneInfo("America/New_York")
# Application portals. A link to one of these is an application link: it goes
# when the posting closes, and other links (program pages) stay. Before a
# posting that applies through another portal is published, add that host here;
# a host missing from this list keeps its application link live after the
# deadline. project_notes.md (Jobs page) has the rest of the closing rule.
APPLICATION_HOSTS = ("apply.interfolio.com", "etap.nsf.gov")
EXT_LINK = re.compile(r'<a\s[^>]*href="(?:https?:)?//[^"]*"[^>]*>(?P<text>.*?)</a>', re.S)
APPLY_LINK = re.compile(
    r'<a\s(?P<attrs>[^>]*href="(?:https?:)?//(?:'
    + "|".join(re.escape(h) for h in APPLICATION_HOSTS)
    + r')[/"][^>]*)>(?P<text>.*?)</a>', re.S)


def job_close_moment(close: list[int]) -> datetime:
    """The moment a posting closes: midnight Eastern Time after its closing day."""
    return datetime(*close, tzinfo=JOBS_TZ) + timedelta(days=1)


def process_jobs(data: dict[str, Any], now: datetime | None = None):
    # The status is decided here, once: closed when archived or when the close
    # moment (job_close_moment) has passed. The close moment goes into the page
    # as data-close, and jobs.js closes a posting whose moment passes after the
    # build, the same way. A closed posting loses its application links
    # (APPLY_LINK), keeping the link text; jobs.js removes the ones marked
    # data-apply. Archived postings also lose every other external link, since
    # old program pages expire; local flyers stay. Archival only decides where a
    # posting is listed.
    now = now or datetime.now(timezone.utc)
    for job in data["jobs"]:
        close = job.get("close")
        close_at = job_close_moment(close) if close else None
        if close_at:
            job["close_at"] = close_at.isoformat()
        closed = bool(job.get("archived")) or (close_at is not None and close_at <= now)
        job["status"] = "Closed" if closed else "Open"
        job["open"] = format_date(job["open"])
        if close:
            job["close"] = format_date(close)
        if not closed:
            pattern, repl = APPLY_LINK, r"<a data-apply \g<attrs>>\g<text></a>"
        elif job.get("archived"):
            pattern, repl = EXT_LINK, r"\g<text>"
        else:
            pattern, repl = APPLY_LINK, r"\g<text>"
        for field in ("description", "instructions"):
            if job.get(field):
                job[field] = pattern.sub(repl, job[field])
        if job.get("quals"):
            job["quals"] = [pattern.sub(repl, q) for q in job["quals"]]


def process_publications(data: dict[str, Any]):
    pubs = {
        "book": {
        },
        "journal": {
        },
    }
    file_base = BASE_PATH / "media" / "publications"
    # An in-press article without its first-page image is not listed yet;
    # it appears on its own once the CV feed delivers the PDF and image.
    for typ in pubs.keys():
        data["publications"][typ] = [
            pub for pub in data["publications"][typ]
            if not (pub.get("status") == "press"
                    and image_for(file_base, pub.get("filename", "")) is None)
        ]
    for typ in pubs.keys():
        npubs = len(data["publications"][typ])
        for p, pub in enumerate(data["publications"][typ]):
            # the feed's "number" is the journal issue; "number" here is the
            # running count shown in the list
            if pub.get("number"):
                pub["issue"] = pub["number"]
            pub["number"] = npubs - p

            if len(pub["authors"]) == 1:
                authors = pub["author"][0]
            elif len(pub["authors"]) == 2:
                authors = " and ".join(pub["authors"])
            else:
                authors = ", ".join(pub["authors"][:-1]) + ", and " + pub["authors"][-1]
            pub["authors"] = authors

            if status := pub.get("status"):
                if status == "press":
                    pub["status"] = "in press"
                elif status == "published":
                    pub["status"] = ""

            if "url" in pub: pub["link"] = str(pub["url"])   #make a copy as "link" since url is overwritten here
            if doi := pub.get("doi"):
                pub["url"] = f'<a href="https://doi.org/{doi}" target="_blank" rel="noopener">DOI:{doi}</a>'
                #closed-access papers have no PDF in media/publications (only open-access
                #PDFs and arXiv preprints are hosted), so the snapshot links to the DOI
                pub.setdefault("link", f"https://doi.org/{doi}")
            elif arxiv := pub.get("arxiv"):
                pub["url"] = f'<a href="https://arxiv.org/abs/{arxiv}" target="_blank" rel="noopener">arXiv</a>'
            elif url := pub.get("url"):
                pub["url"] = f'<a href="{url}" target="_blank" rel="noopener">publication</a>'

            if filename := pub.get("filename"):
                pdf_file = file_base / f"{filename}.pdf"
                img_name = image_for(file_base, filename)
                if img_name is not None:
                    pub["imgfile"] = img_name + media_version(file_base, img_name)
                pub["pdf_label"] = "PDF"
                if not pdf_file.exists():
                    #only open-access PDFs are hosted; a closed paper may still have its
                    #arXiv version (the author's own, openly available), linked as "PDF"
                    #like the others
                    arxiv = pub.get("arxiv")
                    if arxiv and (file_base / f"{arxiv}.pdf").exists():
                        pub["filename"] = arxiv
                    else:
                        del pub["filename"]

            # A closed-access article with no hosted copy still has a public author
            # version on arXiv; link it rather than leaving the row without full text.
            if not pub.get("filename") and (arxiv := pub.get("arxiv")):
                pub["arxiv_url"] = f"https://arxiv.org/abs/{arxiv}"

            if bib := pub.get("bibtex"):
                pub["bibtex_key"] = bib.split("{", 1)[1].split(",", 1)[0]

            year = pub["year"]
            if year not in pubs[typ].keys():
                pubs[typ][year] = [pub]
            else:
                pubs[typ][year].append(pub)
    data["publications"] = pubs


def _publication_records(field: str) -> list:
    """Every listed publication's record in one export format, newest year first."""
    data = {"publications": json.loads((DATA_DIR / "publications.json").read_text())}
    process_publications(data)
    entries = []
    for typ in ("journal", "book"):
        for year in sorted(data["publications"][typ], reverse=True):
            entries += [pub[field] for pub in data["publications"][typ][year] if pub.get(field)]
    return entries


def build_bibtex() -> str:
    """All listed publications as one BibTeX file (dist/publications.bib)."""
    header = (
        "% Publications of the Entropy for Energy (S4E) group, Johns Hopkins University\n"
        f"% https://entropy4energy.ai/publications  (exported {date.today().isoformat()})\n"
    )
    return header + "\n" + "\n\n".join(_publication_records("bibtex")) + "\n"


def build_ris() -> str:
    """The same list as RIS (dist/publications.ris), which is what EndNote, Mendeley,
    Zotero, RefWorks and Citavi import. RIS has no comment syntax, so no header."""
    return "\n\n".join(_publication_records("ris")) + "\n"


def build_sitemap(host: str) -> str:
    """The sitemap for one host: the pages canonical to it, and nothing else.
    Add a page here when it is added to HTMLFILES in the Makefile."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for page, priority in SITEMAP[host]:
        lines.append(f"  <url><loc>{host}{page}</loc>"
                     f"<priority>{priority}</priority></url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


# The crawlers that collect pages for training AI models or for AI answers,
# by the names their operators publish. The tools host (s4e.ai, whose files
# chaos.s4e.ai serves too) keeps them off every page, under CHAOS's terms on
# model training (2026-10-24): no use for AI training or AI answers without
# written permission from Johns Hopkins University. Search engines keep the
# pages and the API's help.
AI_CRAWLERS = [
    "GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "Claude-User", "Claude-SearchBot", "anthropic-ai",
    "claude-web", "Google-Extended", "Google-CloudVertexBot", "GoogleOther", "Applebot-Extended", "CCBot",
    "PerplexityBot", "Perplexity-User", "Amazonbot", "Amzn-User", "meta-externalagent", "meta-externalfetcher",
    "meta-webindexer", "MistralAI-Training", "MistralAI-Index", "MistralAI-User", "Bytespider", "cohere-ai",
    "cohere-training-data-crawler", "Diffbot", "Omgilibot", "ImagesiftBot", "Timpibot", "YouBot", "DuckAssistBot",
    "AI2Bot",
]
# The CHAOS Terms of Use, once published: robots.txt and the pages' tdm-policy
# tag link it. Empty until then, and the links are left out.
TERMS_URL = "https://chaos.s4e.ai/terms"


def build_robots(host: str) -> str:
    """robots.txt for one host. Every page stays crawlable for search
    engines: each host serves a copy of the other's pages, and it is the
    canonical link in the page, not a Disallow line, that tells a crawler
    which copy counts. A crawler that is kept out cannot read the canonical
    link at all. The dev build published under /__dev__/ is the exception,
    being a second copy of the live site on the live host. On the tools
    host the AI crawlers are kept out of every page, every other crawler is
    told the same in Content-Signal and Content-Usage, and the API and the
    account pages are left out except the API's help and schema."""
    if host == TOOLS_HOST:
        terms = f" Terms: {TERMS_URL}" if TERMS_URL else ""
        lines = [
            "# No use of these pages for AI training or AI answers without written",
            f"# permission from Johns Hopkins University.{terms}",
            *[f"User-agent: {name}" for name in AI_CRAWLERS],
            "Disallow: /",
            "",
            "User-agent: *",
            "Content-Signal: search=yes, ai-input=no, ai-train=no",
            "Content-Usage: train-ai=n",
            "Allow: /API/?help",
            "Allow: /API/?schema",
            "Disallow: /API/",
            "Disallow: /account",
            "Allow: /",
        ]
    else:
        lines = ["User-agent: *", "Allow: /"]
    if host == LAB_HOST:
        lines += [
            "",
            "# A full copy of every page, rebuilt from the dev branch.",
            "Disallow: /__dev__/",
        ]
    lines += ["", f"Sitemap: {host}sitemap.xml"]
    return "\n".join(lines) + "\n"


def initials(name: str) -> str:
    """First and last initial, for the placeholder tile on the Team page.

    Nicknames in parentheses are skipped, so "Joseph (JT) Anderson" gives JA,
    and hyphenated surnames give one letter, so "Abel-Skinner" gives A.
    """
    words = [w for w in name.split() if w[:1].isalpha()]
    if not words:
        return ""
    first, last = words[0], words[-1]
    return (first[0] + (last[0] if last is not first else "")).upper()


def process_team(data: dict[str, Any]):
    def member_key(member):
        # Order within a group: position first (PhD students above master's
        # students), then seniority (earliest start year in "years", or an
        # optional "start" of the form YYYY-MM-DD when a year is not enough),
        # then the order of the entries in team.json for exact ties.
        years = re.findall(r"\d{4}", str(member.get("years", "")))
        start = str(member.get("start") or (years[0] if years else "9999"))
        return (member.get("rank", 0), start, member["index"])

    groups = [
        {
            "positions": ["Professor", "Assistant Professor"],
            "title": "",
            "implied": [],
        },
        {
            "positions": ["Research Scientist"],
            "title": "Research Scientists",
        },
        {
            "positions": ["Postdoctoral Associate"],
            "title": "Postdocs",
        },
        {
            "positions": ["PhD Student", "Graduate Student", "Master Student", "Master's Student"],
            "title": "Graduate Students",
            "implied": [],
        },
        {
            "positions": ["Undergraduate Student"],
            "title": "Undergraduate Students",
        },
        {
            "positions": ["High School Researcher", "Highschool Student"],
            "title": "High School Researchers",
        },
        {
            "positions": ["Summer Researcher", "Visiting Researcher", "Visiting Student"],
            "title": "Summer and Visiting Researchers",
        },
    ]

    socials = [
        {
            "base": "https://scholar.google.com/citations?user=",
            "icon": '<i class="ai ai-google-scholar-square ai-2x ai-inverse"></i>',
            "key": "gscholar",
        },
        {
            "base": "https://orcid.org/",
            "icon": '<i class="ai ai-orcid-square ai-2x ai-inverse"></i>',
            "key": "orcid",
        },
    ]

    # Assign team members to their groups
    team = {
        "alumni": [],
        "current": [],
    }
    for key in team.keys():
        team[key] = [{"title": grp["title"], "members": []} for grp in groups]
        # Catch-all group if no title fits
        team[key].append({"title": "Affiliates", "members": []})

    # Prof. Oses's awards come from the CV: src/data/awards.json is generated by the
    # s4e feed from honors.json, so this list cannot drift from the CV.
    if awards := data.get("awards"):
        for member in data["team"].values():
            if set(member.get("titles", [])) & set(groups[0]["positions"]):
                member["awards"] = awards

    for index, (member_id, member) in enumerate(data["team"].items()):
        member["id"] = member_id
        member["index"] = index
        # A member without a headshot in src/media/team gets no <img> at all
        # (a broken image with alt text is worse than a blank).
        member["has_photo"] = (BASE_PATH / "media" / "team" / f"{member_id}.webp").exists()
        if not member["has_photo"]:
            member["initials"] = initials(member["name"])
        member_socials = []
        if "socials" in member:
            for social in socials:
                key = social["key"]
                if key in member["socials"]:
                    member_socials.append({
                        "href": f"{social['base']}{member['socials'][key]}",
                        "icon": social["icon"],
                    })
        member["socials"] = member_socials

        key = "alumni" if member.get("alumn") else "current"
        g = 0
        for group in groups:
            p = 0
            for position in group["positions"]:
                if position in member["titles"]:
                    member["rank"] = p  # for sorting
                    # The title line repeats the group heading for most
                    # groups ("Postdoctoral Associate" under "Postdocs"), so
                    # it is dropped there; Graduate Students keeps it because
                    # PhD and master's students share the group.
                    implied = group.get("implied", group["positions"])
                    member["titles_shown"] = [
                        t for t in member["titles"] if t not in implied]
                    team[key][g]["members"].append(member)
                    break
                p += 1
            if p < len(group["positions"]):
                break
            g += 1
        if g == len(groups):
            team[key][-1]["members"].append(member)

    for groups in team.values():
        for group in groups:
            group["members"] = sorted(group["members"], key=member_key)

    # Alumni: one flat list, most recent departure first (then latest start,
    # then last name), so the people who just left sit at the top.
    def alumni_key(member):
        years = re.findall(r"\d{4}", str(member.get("years", "")))
        end = int(years[-1]) if years else 0
        start = int(years[0]) if years else 0
        return (end, start, -ord(member["name"].split()[-1][0].lower()))

    flat = [m for group in team["alumni"] for m in group["members"]]

    # Discard empty groups
    data["team"] = {key: [grp for grp in item if grp["members"]]
                    for key, item in team.items()}
    data["team"]["alumni_flat"] = sorted(flat, key=alumni_key, reverse=True)


NEWS_CATEGORIES = [
    ("welcome", re.compile(r"welcome", re.I)),
    ("award", re.compile(r"\b(wins?|award|named|honored|fellow)", re.I)),
    ("workshop", re.compile(r"\b(workshop|school)\b", re.I)),
    ("talk", re.compile(r"\b(presents?|interview|seminar|speaker|symposium)", re.I)),
]


def news_category(title: str) -> str:
    """Coarse category badge for a news item, derived from its title."""
    for name, pattern in NEWS_CATEGORIES:
        if pattern.search(title):
            return name
    return "news"


def process_news(data: dict[str, Any]):
    by_year: dict[int, list[dict[str, Any]]] = {}
    for index, news_item in enumerate(data["news"], start=1):
        raw = news_item["date"]
        item_date = date(*raw) if isinstance(raw, list) and isinstance(raw[0], int) else None
        news_item["index"] = index
        news_item["year"] = item_date.year if item_date else None
        news_item["date_short"] = item_date.strftime("%b %d").replace(" 0", " ") if item_date else ""
        news_item["date"] = format_date(raw)
        news_item["category"] = news_category(news_item["title"])
        by_year.setdefault(news_item["year"], []).append(news_item)
    years = sorted((y for y in by_year if y is not None), reverse=True)
    data["news_years"] = years
    data["news_by_year"] = [(y, by_year[y]) for y in years]
    # Years before this cutoff are collapsed on the News page.
    data["news_archive_before"] = years[0] - 2 if years else 0
    press_file = DATA_DIR / "press.json"
    if press_file.exists():
        data["press"] = json.loads(press_file.read_text())
        for item in data["press"]:
            item["date"] = format_date(item["date"])


def process_workshops(data: dict[str, Any]):
    for workshop in data["workshops"]:
        workshop_date = [date(*d) for d in workshop["date"]]
        workshop["date"] = format_date(workshop_date)
        workshop_dir = Path(BASE_PATH, "media", "workshops", workshop["id"])
        workshop["has_flyer"] = (workshop_dir / "flyer.webp").exists()
        for session in workshop["sessions"]:
            presenter = session.get("presenter", [])
            if isinstance(presenter, str):
                session["presenter"] = [presenter]
            elif isinstance(presenter, list):
                session["presenter"] = presenter
            else:
                raise TypeError("Presenter must be str or list.")
            if materials := session.get("materials"):
                if materials.startswith("http"):
                    materials_type = "url"
                else:
                    materials_type = "collab"
                session["materials"] = {
                    "link": materials,
                    "type": materials_type,
                }
        # Registration and Resources entries are notes about the event, not
        # talks: they leave the session list. Registration is shown only
        # while the event is still ahead.
        end = workshop_date[-1]
        workshop["upcoming"] = end >= date.today()
        extras = [s for s in workshop["sessions"] if s["title"] in ("Registration", "Resources", "Links")]
        workshop["sessions"] = [s for s in workshop["sessions"] if s not in extras]
        workshop["extras"] = [s for s in extras if s["title"] != "Registration" or workshop["upcoming"]]
        # A workshop-level video is a poster that swaps itself for the player,
        # so the poster image has to be committed; without it, skip the card.
        video = workshop.get("video")
        workshop["has_video"] = bool(video) and (workshop_dir / video["poster"]).exists()
        if video and not workshop["has_video"]:
            print(f"warning: {workshop['id']} has a video but no {video['poster']}",
                  file=sys.stderr)
        workshop["n_recordings"] = sum(1 for s in workshop["sessions"] if s.get("youtube_id"))
        workshop["n_materials"] = sum(1 for s in workshop["sessions"] if s.get("materials"))
        plain = re.sub(r"<[^>]+>", "", workshop["description"]).replace("\n", " ")
        first = re.split(r"(?<=[.!?])\s+", plain.strip(), maxsplit=1)[0]
        workshop["summary"] = first


CHAOS_SET_LABELS = {
    1: "Unaries", 2: "Binaries", 3: "Ternaries", 4: "Quaternaries",
    5: "Quinaries", 6: "Senaries", 7: "Septenaries", 8: "Octonaries",
}


# Periodic table layout for the CHAOS coverage map: one line per grid row,
# "." for an empty cell; the blank line separates the f-block rows.
CHAOS_PTABLE = [
    "H . . . . . . . . . . . . . . . . He",
    "Li Be . . . . . . . . . . B C N O F Ne",
    "Na Mg . . . . . . . . . . Al Si P S Cl Ar",
    "K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr",
    "Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe",
    "Cs Ba La Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn",
    "Fr Ra Ac Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og",
    "",
    ". . . Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu",
    ". . . Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr",
]


def chaos_stats(data: dict[str, Any]):
    """Derived numbers, the coverage map, and the schema.org Dataset record
    for the CHAOS page, all from the "stats" block of chaos.json."""
    st = data["chaos"].get("stats")
    if not st:
        return
    ox = st["oxide"]
    present, needed = ox["coverage_two_cation"]
    ox["coverage_two_cation_pct"] = round(100 * present / needed) if needed else 0
    ox["mixed_anion_systems"] = ox["disordered_systems"] - ox["coverage_systems"]
    as_of = date.fromisoformat(st["as_of"])
    data["chaos"]["as_of_text"] = f"{as_of:%B} {as_of.day}, {as_of.year}"
    per = ox["systems_per_cation"]
    ordered = set(ox["ordered_elements"])
    cells = []
    for row, line in enumerate(CHAOS_PTABLE, start=1):
        for col, sym in enumerate(line.split(), start=1):
            if sym == ".":
                continue
            n = per.get(sym, 0)
            if sym == "O":
                level, title = "anion", "O: the anion of every oxide system"
            elif n:
                level = "l3" if n >= 150 else "l2" if n >= 20 else "l1"
                title = f"{sym}: {n} disordered oxide systems"
            elif sym in ordered:
                level, title = "ref", f"{sym}: ordered oxide calculations"
            else:
                level, title = "none", sym
            cells.append({"symbol": sym, "row": row, "col": col, "level": level,
                          "systems": n, "title": title})
    st["ptable"] = cells
    data["chaos"]["jsonld"] = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "CHAOS: Combinatorial High-throughput Analysis and Optimization for Synthesis",
        "alternateName": "CHAOS",
        "url": "https://s4e.ai/chaos",
        "description": (
            "The first database of first-principles calculations dedicated to "
            f"high-entropy oxides: {ox['disordered_systems']:,} disordered oxide systems, "
            f"each represented by an ensemble of relaxed DFT supercells ({ox['supercells']:,} "
            "in all), with formability, lattice-distortion, solubility and "
            f"configurational-entropy descriptors, and {ox['ordered_entries']:,} ordered "
            "oxide reference calculations. The DFT calculations use the PBE "
            "functional."),
        "keywords": ["high-entropy oxides", "density functional theory", "chemical disorder",
                     "formability", "configurational ensembles", "materials database"],
        "measurementTechnique": "Density functional theory (PBE)",
        "variableMeasured": [r["label"] for r in (st.get("matrix") or {}).get("rows", [])],
        "creator": {"@type": "Organization",
                    "name": "Entropy for Energy Laboratory, Johns Hopkins University",
                    "url": "https://entropy4energy.ai"},
        "isAccessibleForFree": True,
        "license": TERMS_URL,
        "conditionsOfAccess": ("Free personal account, approved for a stated research purpose. "
                               "Research and teaching use under the CHAOS Terms of Use; commercial "
                               "use by license from Johns Hopkins University."),
        "dateModified": st["as_of"],
    }


def process_chaos(data: dict[str, Any]):
    """Turn the flat file list into table rows: label, name, snapshot date."""
    rows = []
    for name in data["chaos"]["files"]:
        m = re.match(r"(\d+)_(\w+?)_(\d{4})-(\d{2})-(\d{2})\.", name)
        if m:
            order = int(m.group(1))
            label = CHAOS_SET_LABELS.get(order, m.group(2).title())
            snapshot = date(int(m.group(3)), int(m.group(4)), int(m.group(5))).strftime("%b %d, %Y")
        else:
            label = "Checksums" if "checksum" in name else name
            snapshot = ""
        rows.append({"label": label, "name": name, "date": snapshot})
    data["chaos"]["file_rows"] = rows
    chaos_stats(data)


def process_loop(data: dict[str, Any]):
    """The date of the counts on the LOOP page, from the "stats" block of
    loop.json."""
    st = data["loop"].get("stats")
    if st:
        as_of = date.fromisoformat(st["as_of"])
        data["loop"]["as_of_text"] = f"{as_of:%B} {as_of.day}, {as_of.year}"


PROCESS_DATA = {
    "chaos": process_chaos,
    "home": process_home,
    "loop": process_loop,
    "jobs": process_jobs,
    "publications": process_publications,
    "team": process_team,
    "workshops": process_workshops,
}


def arg_parser() -> argparse.ArgumentParser:
    """Parse command line arguments.

    Returns:
    --------
    parser: argparse.ArgumentParser
        The argument parser object
    """
    parser = argparse.ArgumentParser(
        prog="build",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "section",
        type=str.lower,
        help="The section to build.",
    )
    parser.add_argument(
        "-e",
        "--extra_data",
        nargs="*",
        default=[],
    )
    parser.add_argument(
        "--root",
        default="",
        help="URL prefix for links in the shell (partials only), e.g. https://s4e.ai/",
    )
    parser.add_argument(
        "--host",
        default=LAB_HOST,
        choices=sorted(SITEMAP),
        help="Canonical host of this build (robots and sitemap only).",
    )
    parser.add_argument(
        "--outdir",
        default="dist/partials",
        help="Where the partials are written (partials only).",
    )
    return parser


def image_for(base: Path, stem: str) -> str | None:
    """Filename of the image for `stem` in `base`, or None. Most images are
    webp; a few line-art figures stayed png because webp was larger."""
    for ext in (".webp", ".png", ".jpg", ".jpeg"):
        if (base / f"{stem}{ext}").exists():
            return f"{stem}{ext}"
    return None


def media_version(base: Path, name: str) -> str:
    """?v=<hash> for a media file served under a name that never changes.

    A re-rendered snapshot keeps its filename and the server sends
    max-age=14400, so without this a reader keeps the old picture for hours
    after a release. Same idea as asset_version, per file."""
    try:
        return "?v=" + hashlib.sha1((base / name).read_bytes()).hexdigest()[:10]
    except OSError:
        return ""



def asset_version() -> str:
    """Short content hash of the stylesheet, the scripts, and the marks in the
    header and footer, used as a cache-busting query string on their URLs.
    The logos are in the hash because they are replaced in place: without it a
    reader keeps the copy their browser cached months ago."""
    h = hashlib.sha1()
    paths = (sorted((BASE_PATH / "css").glob("*.scss"))
             + sorted((BASE_PATH / "js").glob("*.js"))
             + sorted((BASE_PATH / "media" / "footer").glob("*"))
             + sorted((BASE_PATH / "media" / "icons").glob("*")))
    for path in paths:
        h.update(path.read_bytes())
    return h.hexdigest()[:10]


def add_noopener(html: str) -> str:
    """Give every new-tab link rel="noopener".

    Applied to the rendered page rather than to the templates because many links
    live inside hand-written HTML in news.json, jobs.json and workshops.json, which
    the group edits. Doing it here covers those and anything added later, so nobody
    has to remember the attribute.
    """
    return re.sub(r'target="_blank"(?![^>]*\brel=)', 'target="_blank" rel="noopener"', html)


def build_html(section: str = "", extra_data: list = []) -> str:
    """Create a rendered HTML file.

    Parameters:
    -----------
    section: str
        The section/HTML name.
    extra_data: list
        Extra json files to be read in.

    Returns:
    --------
    str
        The rendered HTML file string.
    """
    section = section.removesuffix(".html")

    data = {
        "headers": HEADERS,
        "labels": {h: LABELS.get(h, h.title()) for h in HEADERS},
        "external_links": EXTERNAL_LINKS,
        "section": section,
        "asset_version": asset_version(),
        "root": "",
    }
    data["news"] = json.loads((DATA_DIR / "news.json").read_text())
    process_news(data)
    # Data and Tools: the family of products (CHAOS, LOOP, ...). Loaded on
    # every page so product pages can show the family sub-nav and light the
    # parent tab. Absent on main until the products are published.
    tools_file = DATA_DIR / "tools.json"
    data["tools"] = json.loads(tools_file.read_text()) if tools_file.exists() else None
    section_data_file = DATA_DIR / f"{section}.json"
    if section != "news" and section_data_file.exists():
        data[section] = json.loads(section_data_file.read_text())
    for extra in extra_data:
        extra_file = extra if extra.endswith(".json") else f"{extra}.json"
        extra_section = extra.removesuffix(".json")
        data[extra_section] = json.loads(Path(DATA_DIR / extra_file).read_text())
    if section in PROCESS_DATA:
        PROCESS_DATA[section](data)
    # A product page (CHAOS, LOOP) declares "product" in its data file:
    # name, full_name, optional subnav [{label, href}] and contributors
    # [{name, years}]. base.html uses it for the hero, sub-nav and footer.
    data["product"] = (data.get(section) or {}).get("product") if isinstance(data.get(section), dict) else None
    # A page that belongs to a product without being its main page names the
    # product as "part_of" in its data file, and takes the product's hero,
    # sub-nav entry and footer contributors.
    part_of = (data.get(section) or {}).get("part_of") if isinstance(data.get(section), dict) else None
    product_id = part_of or section
    if part_of:
        data["product"] = json.loads((DATA_DIR / f"{part_of}.json").read_text()).get("product")
    data["product_id"] = product_id
    data["terms_url"] = TERMS_URL
    # A page served on its product's own host (chaos.s4e.ai, loop.s4e.ai) names
    # "site_root" in its data file: the lab site's menu, logo and footer then
    # link to https://s4e.ai/ instead of to the product's host. Its style sheet
    # stays relative: that host serves the site's files, and the fonts load
    # only from the page's own host.
    data["root"] = (data.get(section) or {}).get("site_root", "") if isinstance(data.get(section), dict) else ""
    # Which top-level tab is lit: a product page lights its family tab.
    data["parent"] = "tools" if data["tools"] and any(
        p.get("id") == product_id for p in data["tools"].get("products", [])) else section

    loader = FileSystemLoader(TEMPLATE_DIR)
    env = Environment(loader=loader)
    template = env.get_template(f"{section}.html")
    return add_noopener(template.render(data=data))


# Shell fragments shared with LOOP (Peter's Django app at s4e.ai/loop).
# LOOP fetches https://s4e.ai/partials/<name>.html at request time, so the
# header, nav, sidebar and footer are rendered once, here, and never copied.
# Links carry an absolute root because the fragments are served under a
# different path.
PARTIALS = ["head", "header", "nav", "subnav", "sidebar", "footer"]
# Fragments that differ per product (hero line, footer contributors).
PRODUCT_PARTIALS = ["header", "footer"]


def build_partials(root: str, outdir: Path) -> list[Path]:
    """Write the shell fragments to outdir and return the files written."""
    data = {
        "headers": HEADERS,
        "labels": {h: LABELS.get(h, h.title()) for h in HEADERS},
        "external_links": EXTERNAL_LINKS,
        "section": "",
        "parent": "",
        "asset_version": asset_version(),
        "root": root,
        "product": None,
    }
    data["news"] = json.loads((DATA_DIR / "news.json").read_text())
    process_news(data)
    tools_file = DATA_DIR / "tools.json"
    data["tools"] = json.loads(tools_file.read_text()) if tools_file.exists() else None

    env = Environment(loader=FileSystemLoader(TEMPLATE_DIR))
    outdir.mkdir(parents=True, exist_ok=True)
    written = []

    def write(name: str, filename: str):
        html = env.get_template(f"partials/{name}.html").render(data=data)
        html = "\n".join(line for line in html.splitlines() if line.strip()) + "\n"
        path = outdir / filename
        path.write_text(html)
        written.append(path)

    for name in PARTIALS:
        write(name, f"{name}.html")
    # One header and footer per product: "product" comes from tools.json,
    # contributors from the product's own data file when it exists.
    for item in (data["tools"] or {}).get("products", []):
        product = {"name": item["name"], "full_name": item.get("full_name"),
                   "full_name_html": item.get("full_name_html")}
        product_file = DATA_DIR / f"{item['id']}.json"
        if product_file.exists():
            extra = json.loads(product_file.read_text()).get("product", {})
            product["contributors"] = extra.get("contributors", [])
        data["product"] = product
        for name in PRODUCT_PARTIALS:
            write(name, f"{name}-{item['id']}.html")
        data["product"] = None
    return written


if __name__ == "__main__":
    parser = arg_parser()
    args, _ = parser.parse_known_args()
    if args.section == "bibtex":
        print(build_bibtex(), end="")
    elif args.section == "ris":
        print(build_ris(), end="")
    elif args.section == "robots":
        print(build_robots(args.host), end="")
    elif args.section == "sitemap":
        print(build_sitemap(args.host), end="")
    elif args.section == "partials":
        for path in build_partials(args.root, Path(args.outdir)):
            print(path)
    else:
        print(build_html(args.section, extra_data=args.extra_data))
