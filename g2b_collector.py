"""나라장터 입찰공고 수집 모듈 (app.py 에서 사용)."""
import copy
import datetime as dt
import html
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config.json"
STATE = BASE / "seen_items.json"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
G2B = "https://www.g2b.go.kr"
PAGE = 500  # 한 번에 받는 건수

BID_BODY = {
    "untyBidPbancNo": "", "bidPbancNo": "", "bidPbancOrd": "", "prcmBsneUntyNoOrd": "",
    "prcmBsneSeCd": "0000 조070001 조070002 조070003 조070004 조070005 민079999",
    "bidPbancNm": "", "pbancPstgDt": "", "ldocNoVal": "", "bidPrspPrce": "", "ctrtDmndRcptNo": "",
    "dmstcOvrsSeCd": "", "pbancKndCd": "공440002", "ctrtTyCd": "", "bidCtrtMthdCd": "", "scsbdMthdCd": "",
    "fromBidDt": "", "toBidDt": "", "minBidPrspPrce": "", "maxBidPrspPrce": "",
    "bsneAllYn": "Y", "frcpYn": "Y", "rsrvYn": "Y", "laseYn": "Y", "untyGrpGb": "", "dmstNm": "",
    "pbancPicNm": "", "odnLmtLgdngCd": "", "odnLmtLgdngNm": "", "intpCd": "", "intpNm": "",
    "dtlsPrnmNo": "", "dtlsPrnmNm": "", "slprRcptDdlnYn": "", "lcrtTyCd": "", "isMas": "", "isElpdt": "",
    "oderInstUntyGrpNo": "", "instSearchRangeYn": "", "esdacYn": "", "infoSysCd": "정010029",
    "contxtSeCd": "콘010006", "bidDateType": "R", "brcoOrgnCd": "", "deptOrgnCd": "", "isShop": "",
    "srchTy": "0", "cangParmVal": "", "currentPage": "", "recordCountPerPage": str(PAGE),
    "startIndex": 1, "endIndex": PAGE,
}
BID_HEADERS = {
    "Content-Type": "application/json;charset=UTF-8",
    "Accept": "application/json",
    "Menu-Info": json.dumps({"menuNo": "01175", "menuCangVal": "PNPE001_01",
                             "bsneClsfCd": "%EC%97%85130026", "scrnNo": "00941"}),
}

log = logging.getLogger("g2b")


def clean(s):
    if s is None:
        return ""
    s = html.unescape(html.unescape(str(s)))
    return s.replace("<br/>", " ").replace("<br>", " ").strip()


def dash(s):
    s = clean(s)
    return s if s else "-"


def won(v):
    return f"{int(v):,}원" if isinstance(v, (int, float)) else ""


def load_config():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def new_session(home):
    s = requests.Session()
    s.headers["User-Agent"] = UA
    s.headers["Referer"] = home + "/"
    s.get(home + "/", timeout=30)
    return s


def post_json(s, url, body, headers, tries=3):
    for i in range(tries):
        try:
            r = s.post(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                       headers=headers, timeout=180)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # 네트워크 일시 오류 재시도
            log.warning("요청 실패 (%s/%s) %s: %s", i + 1, tries, url, e)
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"요청 반복 실패: {url}")


# ---------------------------------------------------------------- 나라장터
def match_agency(x, agencies, aliases):
    text = clean(x.get("dmstNm")) + " " + clean(x.get("oderInstUntyGrpNm"))
    for a in agencies:
        if any(n in text for n in [a] + aliases.get(a, [])):
            return a
    return None


def to_row(x):
    """나라장터 입찰공고목록 화면과 같은 열 구성으로 변환."""
    posted = clean(x.get("pbancPstgDt"))  # "2026/12/09 10:49 (2026/12/17 10:00)"
    if " (" in posted:
        post_dt, ddln = posted.split(" (", 1)
        ddln = ddln.rstrip(")")
    else:
        post_dt, ddln = posted, ""
    has_stage = bool(clean(x.get("stepBsneUntNm")))
    if x.get("linkInstPbancLnkUrl"):
        summary = "외부연계공고 입니다."
    else:
        parts = [("공고명", clean(x.get("bidPbancNm"))), ("용역구분", clean(x.get("prcmBsneSeCdNm"))),
                 ("낙찰방법", clean(x.get("scsbdMthdNm"))), ("재입찰", clean(x.get("rbidPrmsYn"))),
                 ("국내/국제 입찰사유", clean(x.get("wtoBidRsnNm"))),
                 ("예가방법", clean(x.get("pnprDcsnMthoNm"))), ("추첨번호공개여부", clean(x.get("drawNoRlsYn"))),
                 ("배정예산", won(x.get("alotBgtAmt"))), ("추정가격", won(x.get("prspPrce")))]
        summary = "\n".join(f"{k} : {v}" for k, v in parts)
    return {
        "업무구분": dash(x.get("prcmBsneSeCdNm")),
        "업무여부": dash(x.get("pbancSeYnNm")),
        "낙찰세부구분": clean(x.get("scsbdMthdDtlsCrtrNm")),
        "구분": dash(x.get("pbancSttsNm")),
        "입찰공고번호": clean(x.get("bidPbancUntyNoOrd")),
        "공고명": clean(x.get("bidPbancNm")),
        "공고기관": clean(x.get("oderInstUntyGrpNm")),
        "수요기관": clean(x.get("dmstNm")),
        "게시일시": post_dt,
        "입찰마감일시": ddln,
        "단계": dash(x.get("stepBsneUntNm")),
        "세부절차": dash(x.get("prssBsneUntNm")),
        "세부절차상태": dash(x.get("bsnePrssPrgrsSeNm")),
        "모의점검": "모의점검" if has_stage else "-",
        "입찰진행": "입찰진행" if has_stage else "-",
        "요약": summary,
        "외부링크": x.get("linkInstPbancLnkUrl") or "",
    }


_local = threading.local()


def _session():
    # 스레드마다 세션을 따로 사용
    if not hasattr(_local, "s"):
        _local.s = new_session(G2B)
    return _local.s


def _fetch_by_agency(inst_type, name, frm, to):
    """기관 조건(inst_type: DMST=수요기관, PBANCINST=공고기관)으로 기간 내 공고를 모두 받음.

    기관명은 나라장터에 등록된 이름의 일부로 검색됩니다 (예: '사회보장정보원').
    """
    rows, page = [], 1
    while True:
        body = copy.deepcopy(BID_BODY)
        body.update(untyGrpGb=inst_type, dmstNm=name, fromBidDt=frm, toBidDt=to, currentPage=str(page),
                    startIndex=(page - 1) * PAGE + 1, endIndex=page * PAGE)
        res = post_json(_session(), G2B + "/pn/pnp/pnpe/BidPbac/selectBidPbacScrollTypeList.do",
                        {"dlBidPbancLstM": body}, BID_HEADERS).get("result", [])
        rows += res
        if len(res) < PAGE or page >= 20:
            return rows
        page += 1


def _norm(s):
    return clean(s).replace(" ", "").lower()


def fetch_g2b_bids(keywords, agencies, aliases, frm, to, progress=None):
    """대상기관(수요기관·공고기관)의 기간 내 공고를 받아서, 공고명에 검색어가 들어간 공고만 남김.

    기관마다 몇 번만 조회하므로 빠릅니다. 기관별 조회는 동시에 진행합니다.
    progress(msg, partial) 은 조회 하나가 끝날 때마다 호출되며 partial 은 그때까지 찾은 결과입니다.
    (화면에서 [중지]를 누르면 이 호출 시점에 조회가 끊깁니다)
    """
    tasks = [(t, n) for a in agencies for n in dict.fromkeys([a] + aliases.get(a, []))
             for t in ("DMST", "PBANCINST")]
    kw_norm = {k: _norm(k) for k in keywords}
    found = {}

    def result():
        return sorted(found.values(), key=lambda r: r["게시일시"], reverse=True)

    pool = ThreadPoolExecutor(max_workers=6)
    try:
        futures = {pool.submit(_fetch_by_agency, t, n, frm, to): (t, n) for t, n in tasks}
        if progress:
            progress(f"나라장터 조회 중 (0/{len(tasks)})", result())
        for done, fut in enumerate(as_completed(futures), 1):
            for x in fut.result():
                title = _norm(x.get("bidPbancNm"))
                hit = [k for k, nk in kw_norm.items() if nk and nk in title]
                agency = match_agency(x, agencies, aliases)
                if not hit or not agency:
                    continue
                key = "G2B:" + (x.get("bidPbancUntyNoOrd") or x.get("untyBidPbancNo", ""))
                if key not in found:
                    row = to_row(x)
                    row.update(key=key, 대상기관=agency, 검색어=hit)
                    found[key] = row
            if progress:
                progress(f"나라장터 조회 중 ({done}/{len(tasks)})", result())
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    log.info("나라장터 대상 공고 %d건 (조회 %d회)", len(found), len(tasks))
    return result()


# ---------------------------------------------------------------- 조회 이력
def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {}


def mark_and_save(bids, save=True):
    """이전 조회 이력과 비교해 각 행에 '신규' 여부를 붙이고, 이력을 갱신."""
    state = load_state()
    seen = state.get("items", {})
    last_run = state.get("last_run")
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    for r in bids:
        r["신규"] = r["key"] not in seen
        r["최초조회"] = seen.get(r["key"], {}).get("first_seen", stamp)
    if save:
        for r in bids:
            if r["신규"]:
                seen[r["key"]] = {"first_seen": stamp, "title": r["공고명"]}
        STATE.write_text(json.dumps({"last_run": stamp, "items": seen}, ensure_ascii=False, indent=1),
                         encoding="utf-8")
    return last_run, stamp
