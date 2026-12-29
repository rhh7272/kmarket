"""나라장터 입찰공고 / 사전규격공개 수집 모듈 (app.py 에서 사용)."""
import copy
import datetime as dt
import html
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

VERSION = 3   # app.py 가 이 파일이 최신인지 확인하는 번호 (행에 들어가는 항목이 바뀌면 올림)

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config.json"
STATE = BASE / "seen_items.json"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
G2B = "https://www.g2b.go.kr"
PAGE = 500  # 한 번에 받는 건수

# 입찰 > 입찰공고 > 입찰공고목록
BID_URL = G2B + "/pn/pnp/pnpe/BidPbac/selectBidPbacScrollTypeList.do"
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

# 발주 > 발주목록 > 사전규격공개
SPEC_URL = G2B + "/pr/prc/prca/OderReq/selectOderReqList.do"
SPEC_BODY = {
    "srchTy": "0002", "srchTyNm": "", "bizNm": "", "tkcgSe": "", "picNm": "", "stepCd": "", "prssCd": "",
    "oderInstUntyGrpNo": "", "oderInstUntyGrpNm": "", "pbancInstUntyGrpNo": "", "pbancInstUntyGrpNm": "",
    "instSearchRangeYn": "", "pbancSearchRangeYn": "", "prgrsBgngYmd": "", "prgrsEndYmd": "",
    "currentPage": 1, "recordCountPerPage": str(PAGE), "preSrchTy": "", "oderPlanPgstCd": "", "myPrnmYn": "",
    "dtlsPrnmNo": "", "dtlsPrnm": "", "itemClsfNo": "", "itemCfnm": "", "itemIdnfNm": "", "hskCd": "", "hskNm": "",
    "prcmBsneSeCd": "", "ctknSeCd": "", "swBizTrgtYn": "", "specRlsYn": "", "bfSpecRegNo": "",
    "oderStYm": "", "oderEdYm": "", "lgdngCd": "", "extlPbfnCtrtDmndNo": "", "extlPbfnAsetDmndNoVal": "",
}
SPEC_HEADERS = {
    "Content-Type": "application/json;charset=UTF-8",
    "Accept": "application/json",
    "Menu-Info": json.dumps({"menuNo": "13713", "menuCangVal": "PRCA001_04",
                             "bsneClsfCd": "%EC%97%85130025", "scrnNo": "00963"}),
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


def ymd(s):
    s = clean(s)
    return f"{s[:4]}/{s[4:6]}/{s[6:8]}" if len(s) == 8 and s.isdigit() else s


def load_config():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


class G2BError(Exception):
    """나라장터에 접속하지 못했을 때 (화면에서 안내 문구로 보여 줌)."""


TIMEOUT = (10, 120)   # (접속 대기, 응답 대기) 초


def new_session(home, tries=3):
    """나라장터 첫 화면을 한 번 열어 쿠키를 받은 세션 (이 쿠키가 없으면 조회가 403 으로 거부됨)."""
    for i in range(tries):
        try:
            s = requests.Session()
            s.headers["User-Agent"] = UA
            s.headers["Referer"] = home + "/"
            s.get(home + "/", timeout=TIMEOUT).raise_for_status()
            return s
        except requests.RequestException as e:
            log.warning("나라장터 접속 실패 (%s/%s): %s", i + 1, tries, e)
            time.sleep(3 * (i + 1))
    raise G2BError("나라장터(www.g2b.go.kr)에 접속하지 못했습니다.")


def post_json(url, body, headers, tries=3):
    for i in range(tries):
        try:
            r = _session().post(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                headers=headers, timeout=TIMEOUT)
            if r.status_code == 403:   # 쿠키가 만료됨 → 세션을 새로 만들어 다시 시도
                _reset_session()
            r.raise_for_status()
            return r.json()
        except G2BError:
            raise
        except Exception as e:  # 네트워크 일시 오류 재시도
            log.warning("요청 실패 (%s/%s) %s: %s", i + 1, tries, url, e)
            time.sleep(3 * (i + 1))
    raise G2BError("나라장터 조회 요청이 계속 실패했습니다.")


# 세션 하나를 모든 조회가 함께 씀 → 나라장터 첫 화면 접속은 앱이 켜진 뒤 한 번만
# (조회할 때마다 여러 번 접속하면 나라장터가 접속을 막을 수 있음)
_lock = threading.Lock()
_shared = None


def _session():
    global _shared
    with _lock:
        if _shared is None:
            _shared = new_session(G2B)
        return _shared


def _reset_session():
    global _shared
    with _lock:
        _shared = None


def _norm(s):
    return clean(s).replace(" ", "").lower()


def _match_agency(names, agencies, aliases):
    text = " ".join(clean(n) for n in names)
    for a in agencies:
        if any(n in text for n in [a] + aliases.get(a, [])):
            return a
    return None


# ---------------------------------------------------------------- 입찰공고
def bid_row(x):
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
    status = dash(x.get("bsnePrssPrgrsSeNm"))
    return {
        "key": "G2B:" + (x.get("bidPbancUntyNoOrd") or x.get("untyBidPbancNo", "")),
        "제목": clean(x.get("bidPbancNm")),
        "날짜": post_dt,
        "진행중": status == "진행중",
        "업무구분": dash(x.get("prcmBsneSeCdNm")),
        "업무여부": dash(x.get("pbancSeYnNm")),
        "낙찰방법": dash(x.get("scsbdMthdNm")),
        "낙찰세부구분": clean(x.get("scsbdMthdDtlsCrtrNm")),
        "구분": dash(x.get("pbancSttsNm")),
        "입찰공고번호": clean(x.get("bidPbancUntyNoOrd")),
        "공고명": clean(x.get("bidPbancNm")),
        "공고기관": clean(x.get("oderInstUntyGrpNm")),
        "수요기관": clean(x.get("dmstNm")),
        "게시일시(입찰마감일시)": f"{post_dt} ({ddln or '-'})",
        "마감일시": ddln,   # 화면에서 '아직 마감 전이면 진행중' 판단에 씀
        "단계": dash(x.get("stepBsneUntNm")),
        "세부절차": dash(x.get("prssBsneUntNm")),
        "세부절차상태": status,
        "모의점검": "모의점검" if has_stage else "-",
        "입찰진행": "입찰진행" if has_stage else "-",
        "예산금액": f"{int(x['alotBgtAmt']):,}" if isinstance(x.get("alotBgtAmt"), (int, float)) else "",
        "요약": summary,
        "외부링크": x.get("linkInstPbancLnkUrl") or "",
        "상세링크": x.get("linkInstPbancLnkUrl") or bid_link(x.get("bidPbancUntyNoOrd")),
    }


def bid_link(no_ord):
    """나라장터 입찰공고상세 화면 주소. no_ord 예: 'R26BK01844337-000'."""
    no, _, ord_ = clean(no_ord).partition("-")
    return f"{G2B}/link/PNPE027_01/single/?bidPbancNo={no}&bidPbancOrd={ord_ or '000'}" if no else ""


def spec_link(reg_no):
    """나라장터 사전규격상세조회 화면 주소."""
    return f"{G2B}/link/PRVA004_02/single/?bfSpecRegNo={reg_no}" if reg_no else ""


def _fetch_bids(inst_type, name, frm, to):
    """입찰공고: 기관 조건(DMST=수요기관, PBANCINST=공고기관)으로 기간 내 공고를 모두 받음.
    기관명은 나라장터에 등록된 이름의 일부로 검색됩니다 (예: '사회보장정보원')."""
    rows, page = [], 1
    while True:
        body = copy.deepcopy(BID_BODY)
        body.update(untyGrpGb=inst_type, dmstNm=name, fromBidDt=frm, toBidDt=to, currentPage=str(page),
                    startIndex=(page - 1) * PAGE + 1, endIndex=page * PAGE)
        res = post_json(BID_URL,{"dlBidPbancLstM": body}, BID_HEADERS).get("result", [])
        rows += res
        if len(res) < PAGE or page >= 20:
            return rows
        page += 1


# ---------------------------------------------------------------- 사전규격공개
def spec_row(x):
    """나라장터 발주목록(사전규격공개) 화면과 같은 열 구성으로 변환."""
    status = dash(x.get("oderPlanPgstNm"))
    no = clean(x.get("oderPlanNo") or x.get("unikey"))
    budget = clean(x.get("bgtSumAmtTxt")) or (f"{x['bgtSumAmt']:,}" if x.get("bgtSumAmt") else "")
    summary = "\n".join(f"{k} : {v}" for k, v in [
        ("사업명", clean(x.get("bizNm"))), ("사전규격등록번호", f"{no} (나라장터 발주목록에서 검색)"),
        ("수요기관", clean(x.get("oderInstUntyGrpNm"))), ("공고기관", clean(x.get("tkcgDeptNm"))),
        ("담당자", clean(x.get("picNm"))), ("진행일자", ymd(x.get("prcsYmd"))), ("진행상태", status),
        ("업체등록수", x.get("bfSpecOpnnCnt") or 0), ("예산금액", f"{budget}원" if budget else "")])
    return {
        "key": "SPEC:" + no,
        "제목": clean(x.get("bizNm")),
        "날짜": ymd(x.get("prcsYmd")),
        "진행중": status == "게시중",   # 사전규격은 '게시중'(의견 접수 중)이 진행중
        "사전규격등록번호": no,
        "업무구분": dash(x.get("prcmBsneSeNm")),
        "업무여부": dash(x.get("pbancSeYnNm")),
        "사업명": clean(x.get("bizNm")),
        "수요기관": clean(x.get("oderInstUntyGrpNm")),
        "공고기관": clean(x.get("tkcgDeptNm")),
        "담당자": clean(x.get("picNm")),
        "진행일자": ymd(x.get("prcsYmd")),
        "사전규격공개일시": ymd(x.get("prcsYmd")),   # 상세 조회 후 실제 공개일시(시:분 포함)로 바뀜
        "마감일시": "",                      # 상세 조회 후 의견등록마감일시가 들어감
        "진행상태": status,
        "참조여부": dash(x.get("rfrnYn")),
        "업체등록수": str(x.get("bfSpecOpnnCnt") or 0),   # 표에서 글자 열로 통일
        "예산금액": budget,
        "요약": summary,
        "상세링크": spec_link(no),
    }


def _fetch_specs(inst_field, name, frm, to):
    """사전규격공개: 기관 조건(oderInstUntyGrpNm=수요기관, pbancInstUntyGrpNm=공고기관)으로 기간 내 목록을 모두 받음."""
    rows, page = [], 1
    while True:
        body = dict(SPEC_BODY)
        body.update({inst_field: name, "prgrsBgngYmd": frm, "prgrsEndYmd": to, "currentPage": page})
        res = post_json(SPEC_URL,{"dlOderReqSrchM": body}, SPEC_HEADERS).get("dlOderReqL") or []
        rows += res
        if len(res) < PAGE or page >= 20:
            return rows
        page += 1


# 사전규격상세조회 화면 (의견등록마감일시·공개일시는 목록에 없고 상세에만 있음)
SPEC_DETAIL_URL = G2B + "/pn/pnz/pnza/BfSpec/selectBfSpec.do"
SPEC_DETAIL_HEADERS = {
    "Content-Type": "application/json;charset=UTF-8",
    "Accept": "application/json",
    "Menu-Info": json.dumps({"menuNo": "01141", "menuCangVal": "PRVA004_02",
                             "bsneClsfCd": "%EC%97%85130025", "scrnNo": "05929"}),
}
_spec_cache = {}   # 마감된 사전규격의 상세 정보 (더 바뀌지 않으므로 앱이 켜져 있는 동안 다시 받지 않음)


def _spec_detail(reg_no):
    """사전규격 상세에서 (공개일시, 의견등록마감일시) 를 받음. 예: ('2026/12/04 14:29', '2026/12/09 23:59')"""
    m = post_json(SPEC_DETAIL_URL, {"dlParamM": {"bfSpecRegNo": reg_no, "prcmBsneSeCd": "", "opnnSqno": "",
                                                 "jobType": ""}}, SPEC_DETAIL_HEADERS).get("dlBfSpecM") or {}
    return clean(m.get("specRlsDt")), clean(m.get("opnnRegDdlnDt"))


def _apply_spec_detail(r, info):
    rls, ddln = info
    if rls:
        r["사전규격공개일시"] = r["날짜"] = rls
    r["마감일시"] = ddln
    r["요약"] += f"\n사전규격공개일시 : {rls or '-'}\n의견등록마감일시 : {ddln or '-'}"


# ---------------------------------------------------------------- 조회
WORKERS = 6   # 나라장터에 동시에 보내는 요청 수 (너무 많으면 접속이 막힐 수 있음)


def _split_period(frm, to, days):
    """'YYYYMMDD' 기간을 days 일씩 겹치지 않게 나눔. 예: 6개월 → 한 달씩 6~7구간."""
    s, e = dt.datetime.strptime(frm, "%Y%m%d").date(), dt.datetime.strptime(to, "%Y%m%d").date()
    out = []
    while s <= e:
        end = min(e, s + dt.timedelta(days=days - 1))
        out.append((f"{s:%Y%m%d}", f"{end:%Y%m%d}"))
        s = end + dt.timedelta(days=1)
    return out


def fetch_all(keywords, agencies, aliases, frm, to, progress=None):
    """대상기관(수요기관·공고기관)의 입찰공고와 사전규격공개를 받아서, 제목에 검색어가 들어간 것만 남김.

    기관마다 몇 번만 조회하므로 빠르며, 조회는 동시에 진행합니다.
    반환: {"bids": [...], "specs": [...]}  (각각 게시일·진행일자 최신순)
    progress(msg, partial) 은 조회 하나가 끝날 때마다 호출되며 partial 은 그때까지 찾은 결과입니다.
    (화면에서 [중지]를 누르면 이 호출 시점에 조회가 끊깁니다)
    """
    names = list(dict.fromkeys(n for a in agencies for n in [a] + aliases.get(a, [])))
    # 나라장터는 기관명 일부로 찾으므로 '한국보건의료정보원'은 '보건의료정보원' 결과에 다 들어 있음 → 긴 이름은 빼서 호출 수를 줄임
    names = [n for n in names if not any(o != n and o in n for o in names)]
    # 공고기관(PBANCINST) 조회는 기간이 길수록 느려서(6개월 약 4.5초) 한 달씩 나눠 동시에 찾음 (약 1.5초)
    # 수요기관(DMST) 조회는 나라장터가 한 번에 최대 1년까지만 받아 줌 (넘으면 422 오류) → 반년씩 나눔
    tasks = ([("bids", _fetch_bids, "DMST", n, f, t) for n in names for f, t in _split_period(frm, to, 184)]
             + [("bids", _fetch_bids, "PBANCINST", n, f, t) for n in names for f, t in _split_period(frm, to, 31)]
             + [("specs", _fetch_specs, f, n, frm, to) for n in names for f in ("oderInstUntyGrpNm", "pbancInstUntyGrpNm")])
    kw_norm = {k: _norm(k) for k in keywords}
    found = {"bids": {}, "specs": {}}

    def result():
        return {kind: sorted(rows.values(), key=lambda r: r["날짜"], reverse=True) for kind, rows in found.items()}

    def add(kind, x):
        if kind == "bids":
            row, org = bid_row(x), [x.get("dmstNm"), x.get("oderInstUntyGrpNm")]
        else:
            row, org = spec_row(x), [x.get("oderInstUntyGrpNm"), x.get("tkcgDeptNm")]
        if row["업무구분"] == "물품":   # 업무구분이 물품인 것은 입찰·사전규격 모두 제외
            return
        title = _norm(row["제목"])
        hit = [k for k, nk in kw_norm.items() if nk and nk in title]
        agency = _match_agency(org, agencies, aliases)
        if hit and agency and row["key"] not in found[kind]:
            row.update(대상기관=agency, 검색어=hit)
            found[kind][row["key"]] = row

    _session()   # 첫 접속을 먼저 해 둠 (실패하면 여기서 G2BError)
    pool = ThreadPoolExecutor(max_workers=WORKERS)   # 동시에 몇 건까지만 (나라장터 부담 줄이기)
    try:
        futures = {pool.submit(fn, arg, n, f, t): kind for kind, fn, arg, n, f, t in tasks}
        if progress:
            progress(f"나라장터 조회 중 (0/{len(tasks)})", result())
        for done, fut in enumerate(as_completed(futures), 1):
            for x in fut.result():
                add(futures[fut], x)
            if progress:
                progress(f"나라장터 조회 중 ({done}/{len(tasks)})", result())

        # 사전규격: 상세에서 의견등록마감일시(마감일시 칸에 표시)와 공개일시를 받아 채움
        specs = list(found["specs"].values())
        need = [r for r in specs if r["key"] not in _spec_cache]
        for r in specs:
            if r["key"] in _spec_cache:
                _apply_spec_detail(r, _spec_cache[r["key"]])
        futures = {pool.submit(_spec_detail, r["사전규격등록번호"]): r for r in need}
        for done, fut in enumerate(as_completed(futures), 1):
            r = futures[fut]
            try:
                info = fut.result()
            except Exception as e:   # 상세 하나가 실패해도 목록은 보여 줌 (마감일시만 빈칸)
                log.warning("사전규격 상세 조회 실패 %s: %s", r["사전규격등록번호"], e)
                continue
            _apply_spec_detail(r, info)
            if r["진행상태"] == "마감":
                _spec_cache[r["key"]] = info
            if progress:
                progress(f"사전규격 마감일시 조회 중 ({done}/{len(need)})", result())
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    res = result()
    log.info("입찰공고 %d건, 사전규격 %d건 (조회 %d회 + 사전규격 상세 %d회)",
             len(res["bids"]), len(res["specs"]), len(tasks), len(need))
    return res


# ---------------------------------------------------------------- 선정업체 이력 (5년)
# 조달데이터허브 보고서는 로그인해야 열려서, 같은 정보가 있는 나라장터
# 입찰 > 개찰/낙찰 > 개찰결과분류조회 / 개찰결과 화면을 씀 (로그인 필요 없음)
ONBS_LIST_URL = G2B + "/pb/pbo/pboc/OnbsRslt/selectOnbsRsltClsfList.do"
ONBS_LIST_HEADERS = {
    "Content-Type": "application/json;charset=UTF-8", "Accept": "application/json",
    "Menu-Info": json.dumps({"menuNo": "01522", "menuCangVal": "PBOC006_01",
                             "bsneClsfCd": "%EC%97%85130028", "scrnNo": "02117"}),
}
ONBS_DETAIL_URL = G2B + "/pb/pbo/pboc/OnbsRslt/selectOnbsRsltSbidGods.do"
ONBS_DETAIL_HEADERS = {
    "Content-Type": "application/json;charset=UTF-8", "Accept": "application/json",
    "Menu-Info": json.dumps({"menuNo": "01523", "menuCangVal": "PBOC007_01",
                             "bsneClsfCd": "%EC%97%85130028", "scrnNo": "02128"}),
}
HISTORY_YEARS = 5
_onbs_cache = {}   # 개찰이 끝난 공고의 업체 결과는 바뀌지 않으므로 앱이 켜져 있는 동안 재사용

_YEAR_PAT = re.compile(r"[\(\[]?\s*(?:19|20)\d{2}\s*(?:년도|년|~\s*(?:19|20)?\d{2,4}\s*년?)?\s*[\)\]]?")
_NOISE_PAT = re.compile(r"[\(\[]\s*(?:긴급|재공고|재입찰|변경|정정|취소|\d+\s*차(?:년도)?)\s*[\)\]]")


def history_term(title):
    """사업명에서 해마다 바뀌는 부분(연도, (긴급)·(2차) 등)을 빼서 과거 공고 검색어로 씀.
    예: '2027년 지역보건의료정보시스템 유지관리' → '지역보건의료정보시스템 유지관리'"""
    t = _NOISE_PAT.sub(" ", clean(title))
    t = _YEAR_PAT.sub(" ", t)
    t = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", t)          # 괄호 안 (HINS)·(행복이음) 등은 해마다 다르게 적혀서 뺌
    t = re.sub(r"\s+", " ", t).strip(" -·_")
    t = re.sub(r"\s*(사업|용역)$", "", t)                    # '… 유지관리 사업' / '… 유지관리' 둘 다 찾도록
    return t.strip(" -·_")


def short_term(term):
    """결과가 없을 때 다시 찾을 짧은 검색어: 첫 낱말(보통 시스템 이름). 예: '전자의무기록시스템 인증관리 포털' → '전자의무기록시스템'"""
    first = term.split(" ")[0] if term else ""
    return first if len(first) >= 4 and first != term else ""


def _num(v):
    """'2065000000' / 2065000000 / '' → int 또는 None (협상 건은 금액이 글자로 옴)."""
    try:
        return int(float(str(v).replace(",", ""))) if v not in (None, "") else None
    except ValueError:
        return None


def _onbs_detail(x):
    """개찰결과 상세: 투찰 업체 전부(순위순)와 공고 정보.
    투찰률은 나라장터 값(예정가격 대비)을 쓰고, 협상 건처럼 비어 있으면 배정예산 대비로 계산함."""
    key = x["bidPbancNoPbancOrd"] + "/" + clean(x.get("bidClsfNo")) + "/" + clean(x.get("bidPrgrsOrd"))
    if key in _onbs_cache:
        return _onbs_cache[key]
    firms, info, page = [], {}, 1
    while True:
        body = {"bidPbancNo": x["bidPbancNo"], "bidPbancOrd": x["bidPbancOrd"], "bidClsfNo": x.get("bidClsfNo") or "1",
                "bidPrgrsOrd": x.get("bidPrgrsOrd") or "000", "prcmBsneSeCd": x.get("prcmBsneSeCd") or "",
                "bidPgstCd": x.get("bidPgstCd") or "", "bzmnRegNo": "", "reOpenPbancYN": "",
                "currentPage": page, "recordCountPerPage": "100"}
        res = post_json(ONBS_DETAIL_URL, {"dlSrchOnbsRsltBidInM": body}, ONBS_DETAIL_HEADERS).get("result") or {}
        info = info or (res.get("bidInfo") or {})
        part = res.get("successBidInfo") or []
        firms += part
        if not part or part[-1].get("nextRowYn") != "Y" or page >= 10:
            break
        page += 1
    budget = _num(info.get("alotBgtAmt"))
    out = []
    for f in sorted(firms, key=lambda f: (_num(f.get("onbsRnkg")) or 9999, _num(f.get("onbsRnkgOrd")) or 0)):
        amt, rate = _num(f.get("bdngAmt")), clean(f.get("bdrt"))
        out.append({"순위": _num(f.get("onbsRnkg")) or "", "업체명": clean(f.get("grpNm")), "대표자": clean(f.get("rprsvNm")),
                    "사업자등록번호": clean(f.get("bzmnRegNo")), "투찰금액": amt,
                    "투찰률": f"{rate}%" if rate else (f"예산대비 {amt / budget * 100:.2f}%" if amt and budget else ""),
                    "비고": clean(f.get("etc")), "투찰일시": clean(f.get("slprRcptnDt"))})
    result = {"업체": out, "낙찰방법": clean(info.get("scsbdMthdNm")), "배정예산": budget,
              "추정가격": _num(info.get("prspPrce"))}
    _onbs_cache[key] = result
    return result

def fetch_history(term, agency=None, aliases=None, years=HISTORY_YEARS, today=None):
    """사업명 검색어로 최근 N년 개찰결과를 찾아 1순위(선정) 업체를 붙여 돌려줌 (개찰일 최신순).
    agency 를 주면 수요기관이 그 기관(별칭 포함)인 공고만 남김."""
    today = today or dt.date.today()
    body = {"bidPbancNo": "", "bidPbancOrd": "", "bidPbancNm": term,
            "prcmBsneSeCd": "0000 조070001 조070002 조070003 조070004 조070005",
            "frcpYn": "Y", "rsrvYn": "Y", "laseYn": "Y", "chkBsneAllYn": "Y",
            "lastIndex": 500, "firstIndex": 1, "inqEnd": "Y", "stepBarYn": "", "pbancKndCd": "공440002"}
    # 나라장터 개찰결과 검색은 기간에 비례해 느림 (5년 한 번 30초+, 1년 7초) → 반년씩 나눠 한꺼번에 찾음 (약 4초)
    start = today.replace(year=today.year - years, day=min(today.day, 28) if today.month == 2 else today.day)
    spans = _split_period(f"{start + dt.timedelta(days=1):%Y%m%d}", f"{today:%Y%m%d}", 183)

    def one(span):
        b = dict(body, onbsYmdStr=span[0], onbsYmdEnd=span[1])
        return (post_json(ONBS_LIST_URL, {"dlSrchOnbsRsltClsfListInM": b}, ONBS_LIST_HEADERS)
                .get("result") or {}).get("onbsRsltClsfList") or []

    with ThreadPoolExecutor(max_workers=len(spans)) as pool:   # 반년 10구간을 한꺼번에 (클릭할 때 한 번뿐이라 부담 적음)
        seen, items = set(), []
        for part in pool.map(one, spans):
            for x in part:
                k = (x.get("bidPbancNoPbancOrd"), x.get("bidClsfNo"), x.get("bidPrgrsOrd"))
                if k not in seen:
                    seen.add(k)
                    items.append(x)
    if agency:
        items = [x for x in items if _match_agency([x.get("dmstGrpNm")], [agency], aliases or {})]
    done = [x for x in items if clean(x.get("bidPgstCd")) == "개찰완료"]
    found = {}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = {pool.submit(_onbs_detail, x): x["bidPbancNoPbancOrd"] for x in done}
        for f in as_completed(futs):
            try:
                found[futs[f]] = f.result()
            except Exception as e:   # 하나가 실패해도 나머지는 보여 줌
                log.warning("개찰결과 상세 실패 %s: %s", futs[f], e)
    rows = []
    for x in items:
        no = x["bidPbancNoPbancOrd"]
        d = found.get(no) or {"업체": [], "낙찰방법": "", "배정예산": None, "추정가격": None}
        top = d["업체"][0] if d["업체"] else {}
        rows.append({"개찰일": clean(x.get("onbsPrnmntDt"))[:10], "공고명": clean(x.get("bidPbancNm")),
                     "결과": clean(x.get("bidPgstCd")), "1순위 업체": top.get("업체명", ""),
                     "투찰금액": f"{top['투찰금액']:,}" if top.get("투찰금액") else "",
                     "투찰률": top.get("투찰률", ""), "참가업체수": len(d["업체"]) or "",
                     "수요기관": clean(x.get("dmstGrpNm")), "낙찰방법": d["낙찰방법"],
                     "배정예산": d["배정예산"], "업체": d["업체"],
                     "공고번호": no, "상세링크": bid_link(no)})
    rows.sort(key=lambda r: (r["개찰일"], r["공고번호"]), reverse=True)
    log.info("선정업체 이력 '%s' (%s): 개찰결과 %d건, 상세 %d회", term, agency or "기관 무관", len(rows), len(done))
    return rows


# ---------------------------------------------------------------- 조회 이력
def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {}


def mark_and_save(rows, save=True):
    """이전 조회 이력과 비교해 각 행에 '신규' 여부를 붙이고, 이력을 갱신.

    신규 = 오늘 처음 조회된 항목. 같은 날 다시 조회해도 [신규]가 유지되고,
    다음 날 이후 조회할 때부터 [신규]가 없어집니다.
    """
    state = load_state()
    seen = state.get("items", {})
    last_run = state.get("last_run")
    now = dt.datetime.now()
    stamp, today = now.strftime("%Y-%m-%d %H:%M"), now.strftime("%Y-%m-%d")
    for r in rows:
        first = seen.get(r["key"], {}).get("first_seen", stamp)
        r["최초조회"] = first
        r["신규"] = first[:10] == today
    if save:
        for r in rows:
            if r["key"] not in seen:
                seen[r["key"]] = {"first_seen": stamp, "title": r["제목"]}
        STATE.write_text(json.dumps({"last_run": stamp, "items": seen}, ensure_ascii=False, indent=1),
                         encoding="utf-8")
    return last_run, stamp
